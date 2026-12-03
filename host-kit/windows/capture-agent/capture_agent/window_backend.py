"""Window/monitor backend abstraction, dry-run mutation barrier, simulated backend, and Win32 ctypes backend."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, replace
import sys
from typing import Any

from .config import WindowSelectorConfig
from .models import FrameMargins, MonitorInfo, MovePlan, Rect, WindowInfo, WindowSnapshot


class WindowBackendError(RuntimeError):
    """Raised when a window backend cannot initialize or perform a required query."""


@dataclass(frozen=True)
class BackendActionResult:
    """Outcome of a backend move or restore call."""

    ok: bool
    mutated: bool
    detail: str = ""
    error_code: int | None = None
    is_access_denied: bool = False


@dataclass(frozen=True)
class WindowSelectionResult:
    """Outcome of matching a WindowSelectorConfig against candidate windows."""

    window: WindowInfo | None
    ambiguous_matches: tuple[WindowInfo, ...] = ()

    @property
    def is_ambiguous(self) -> bool:
        return len(self.ambiguous_matches) > 1


def _normalize_process_name(name: str) -> str:
    n = name.strip().casefold()
    if n.endswith(".exe"):
        n = n[:-4]
    return n


def verify_snapshot_identity(snapshot: WindowSnapshot, live: WindowInfo) -> tuple[bool, str]:
    """Verify live window still belongs to the exact process/window captured in snapshot."""
    if snapshot.pid > 0 and live.pid != snapshot.pid:
        return (False, f"RESTORE_SKIP_IDENTITY_MISMATCH: hwnd=0x{snapshot.hwnd:X} pid changed {snapshot.pid} -> {live.pid}")
    if (
        snapshot.process_create_time is not None
        and live.process_create_time is not None
        and live.process_create_time != snapshot.process_create_time
    ):
        return (
            False,
            f"RESTORE_SKIP_IDENTITY_MISMATCH: hwnd=0x{snapshot.hwnd:X} process creation time changed "
            f"{snapshot.process_create_time} -> {live.process_create_time}",
        )
    if (
        snapshot.process_name
        and live.process_name
        and _normalize_process_name(snapshot.process_name) != _normalize_process_name(live.process_name)
    ):
        return (
            False,
            f"RESTORE_SKIP_IDENTITY_MISMATCH: hwnd=0x{snapshot.hwnd:X} process changed "
            f"{snapshot.process_name!r} -> {live.process_name!r}",
        )
    return (True, "identity verified")


def match_window_selector(win: WindowInfo, selector: WindowSelectorConfig) -> bool:
    """Return True iff win satisfies every configured constraint in selector."""
    if selector.visible_only and not win.is_visible:
        return False
    if win.is_minimized and not selector.include_minimized:
        return False
    if selector.exclude_cloaked and win.is_cloaked:
        return False
    if selector.exclude_tool_windows and win.is_tool_window:
        return False
    if selector.exclude_owned_windows and win.is_owned:
        return False
    if selector.exclude_zero_area and not win.is_minimized and win.rect.area <= 0:
        return False
    if selector.exclude_title_regex is not None and selector.exclude_title_regex.search(win.title):
        return False
    if selector.title_contains is not None:
        if selector.title_contains.casefold() not in win.title.casefold():
            return False
    if selector.title_regex is not None:
        if not selector.title_regex.search(win.title):
            return False
    if selector.process_name is not None:
        if _normalize_process_name(win.process_name) != _normalize_process_name(selector.process_name):
            return False
    if selector.class_name is not None:
        if win.class_name.casefold() != selector.class_name.casefold():
            return False
    if selector.class_regex is not None:
        if not selector.class_regex.search(win.class_name):
            return False
    return True


def resolve_window_selector(
    windows: Sequence[WindowInfo],
    selector: WindowSelectorConfig,
) -> WindowSelectionResult:
    """Resolve selector against windows, failing closed on ambiguity when configured."""
    matches = [w for w in windows if match_window_selector(w, selector)]
    if not matches:
        return WindowSelectionResult(window=None)
    if len(matches) == 1:
        return WindowSelectionResult(window=matches[0])

    if selector.on_multiple == "fail_closed":
        ordered = tuple(sorted(matches, key=lambda w: w.hwnd))
        return WindowSelectionResult(window=None, ambiguous_matches=ordered)

    if selector.on_multiple == "prefer_largest":
        matches.sort(key=lambda w: (1 if w.is_minimized else 0, -w.rect.area, w.hwnd))
        return WindowSelectionResult(window=matches[0])

    # "first"
    matches.sort(key=lambda w: (1 if w.is_minimized else 0, w.hwnd))
    return WindowSelectionResult(window=matches[0])


def select_best_window(
    windows: Sequence[WindowInfo],
    selector: WindowSelectorConfig,
) -> WindowInfo | None:
    """Convenience wrapper returning the matched window or None (including on fail-closed ambiguity)."""
    return resolve_window_selector(windows, selector).window


class WindowBackend(ABC):
    """Abstract interface for monitor enumeration, window discovery, and window manipulation."""

    def __init__(self, *, dry_run: bool = False) -> None:
        self.dry_run = dry_run

    @abstractmethod
    def list_monitors(self) -> list[MonitorInfo]:
        """Enumerate attached display monitors in physical pixels."""

    @abstractmethod
    def list_windows(self, *, include_invisible: bool = False) -> list[WindowInfo]:
        """Enumerate top-level windows."""

    def find_window(self, selector: WindowSelectorConfig) -> WindowInfo | None:
        """Find the best window matching selector (returns None if ambiguous under fail_closed)."""
        windows = self.list_windows(include_invisible=not selector.visible_only)
        return select_best_window(windows, selector)

    @abstractmethod
    def get_window(self, hwnd: int) -> WindowInfo | None:
        """Fetch current metadata for a specific window handle, or None if gone."""

    @abstractmethod
    def move_window(self, plan: MovePlan) -> BackendActionResult:
        """Apply a MovePlan. Must never mutate when dry_run is True."""

    @abstractmethod
    def restore_window(self, snapshot: WindowSnapshot) -> BackendActionResult:
        """Restore a window to a previously captured WindowSnapshot."""


class DryRunGuardBackend(WindowBackend):
    """Structural dry-run mutation barrier wrapping any WindowBackend.

    Read-only queries delegate to the inner backend; move_window and restore_window
    never call the inner backend under any circumstances.
    """

    def __init__(self, inner: WindowBackend) -> None:
        super().__init__(dry_run=True)
        self._inner = inner
        self._inner.dry_run = True
        self.suppressed_moves: int = 0
        self.suppressed_restores: int = 0

    @property
    def inner(self) -> WindowBackend:
        return self._inner

    def list_monitors(self) -> list[MonitorInfo]:
        return self._inner.list_monitors()

    def list_windows(self, *, include_invisible: bool = False) -> list[WindowInfo]:
        return self._inner.list_windows(include_invisible=include_invisible)

    def get_window(self, hwnd: int) -> WindowInfo | None:
        return self._inner.get_window(hwnd)

    def move_window(self, plan: MovePlan) -> BackendActionResult:
        self.suppressed_moves += 1
        return BackendActionResult(
            ok=True,
            mutated=False,
            detail=f"dry-run barrier: blocked move_window for hwnd=0x{plan.hwnd:X}",
        )

    def restore_window(self, snapshot: WindowSnapshot) -> BackendActionResult:
        self.suppressed_restores += 1
        return BackendActionResult(
            ok=True,
            mutated=False,
            detail=f"dry-run barrier: blocked restore_window for hwnd=0x{snapshot.hwnd:X}",
        )


class SimulatedWindowBackend(WindowBackend):
    """In-memory deterministic window backend for unit tests and --simulate runs."""

    def __init__(
        self,
        monitors: Sequence[MonitorInfo],
        windows: Sequence[WindowInfo] = (),
        *,
        dry_run: bool = False,
    ) -> None:
        super().__init__(dry_run=dry_run)
        self._monitors: list[MonitorInfo] = list(monitors)
        self._windows: dict[int, WindowInfo] = {w.hwnd: w for w in windows}
        self._access_denied_hwnds: set[int] = set()
        self.mutation_count: int = 0
        self.move_history: list[MovePlan] = []
        self.restore_history: list[WindowSnapshot] = []
        self.unmaximize_count: int = 0

    def list_monitors(self) -> list[MonitorInfo]:
        return list(self._monitors)

    def list_windows(self, *, include_invisible: bool = False) -> list[WindowInfo]:
        result = list(self._windows.values())
        if not include_invisible:
            result = [w for w in result if w.is_visible]
        result.sort(key=lambda w: w.hwnd)
        return result

    def get_window(self, hwnd: int) -> WindowInfo | None:
        return self._windows.get(hwnd)

    def move_window(self, plan: MovePlan) -> BackendActionResult:
        if self.dry_run:
            return BackendActionResult(
                ok=True,
                mutated=False,
                detail=f"dry-run: move suppressed for hwnd=0x{plan.hwnd:X}",
            )
        win = self._windows.get(plan.hwnd)
        if win is None:
            return BackendActionResult(ok=False, mutated=False, detail=f"window hwnd=0x{plan.hwnd:X} no longer exists")
        if plan.hwnd in self._access_denied_hwnds:
            return BackendActionResult(
                ok=False,
                mutated=False,
                error_code=5,
                is_access_denied=True,
                detail=f"ERROR_ACCESS_DENIED (5): UIPI elevation mismatch for hwnd=0x{plan.hwnd:X}",
            )
        if win.is_hung:
            return BackendActionResult(ok=False, mutated=False, detail=f"window hwnd=0x{plan.hwnd:X} is hung")
        if win.is_cloaked:
            return BackendActionResult(ok=False, mutated=False, detail=f"window hwnd=0x{plan.hwnd:X} is cloaked")
        if win.is_user_dragging:
            return BackendActionResult(ok=False, mutated=False, detail=f"window hwnd=0x{plan.hwnd:X} is being dragged")
        if win.is_maximized and not plan.restore_if_maximized:
            return BackendActionResult(
                ok=False,
                mutated=False,
                detail=f"window hwnd=0x{plan.hwnd:X} is maximized and restore_if_maximized=false",
            )

        if win.is_maximized and plan.restore_if_maximized:
            self.unmaximize_count += 1

        new_rect = plan.apply_rect
        new_visible = win.frame_margins.shrink(new_rect)
        new_client = win.client_margins.shrink(new_rect)
        new_maximized = False if plan.restore_if_maximized else win.is_maximized
        new_topmost = win.topmost if plan.topmost is None else plan.topmost

        updated = replace(
            win,
            rect=new_rect,
            visible_rect=new_visible,
            client_rect=new_client,
            normal_rect=new_rect,
            is_maximized=new_maximized,
            topmost=new_topmost,
        )
        self._windows[plan.hwnd] = updated
        self.mutation_count += 1
        self.move_history.append(plan)
        return BackendActionResult(
            ok=True,
            mutated=True,
            detail=f"moved hwnd=0x{plan.hwnd:X} to {new_rect.format_short()}",
        )

    def restore_window(self, snapshot: WindowSnapshot) -> BackendActionResult:
        if self.dry_run:
            return BackendActionResult(
                ok=True,
                mutated=False,
                detail=f"dry-run: restore suppressed for hwnd=0x{snapshot.hwnd:X}",
            )
        win = self._windows.get(snapshot.hwnd)
        if win is None:
            return BackendActionResult(ok=False, mutated=False, detail=f"RESTORE_SKIP_MISSING: hwnd=0x{snapshot.hwnd:X}")

        id_ok, id_detail = verify_snapshot_identity(snapshot, win)
        if not id_ok:
            return BackendActionResult(ok=False, mutated=False, detail=id_detail)

        if snapshot.hwnd in self._access_denied_hwnds:
            return BackendActionResult(
                ok=False,
                mutated=False,
                error_code=5,
                is_access_denied=True,
                detail=f"ERROR_ACCESS_DENIED (5): UIPI elevation mismatch restoring hwnd=0x{snapshot.hwnd:X}",
            )
        if win.is_hung:
            return BackendActionResult(ok=False, mutated=False, detail=f"window hwnd=0x{snapshot.hwnd:X} is hung")

        restore_rect = snapshot.rect
        restore_normal = snapshot.normal_rect if snapshot.normal_rect is not None else snapshot.rect
        updated = replace(
            win,
            rect=restore_rect,
            visible_rect=win.frame_margins.shrink(restore_rect),
            client_rect=win.client_margins.shrink(restore_rect),
            normal_rect=restore_normal,
            is_minimized=snapshot.is_minimized,
            is_maximized=snapshot.is_maximized,
            topmost=snapshot.topmost,
        )
        self._windows[snapshot.hwnd] = updated
        self.mutation_count += 1
        self.restore_history.append(snapshot)
        return BackendActionResult(
            ok=True,
            mutated=True,
            detail=f"restored hwnd=0x{snapshot.hwnd:X} to {restore_rect.format_short()}",
        )

    # --- Test/simulation state mutators ---

    def add_window(self, win: WindowInfo) -> None:
        self._windows[win.hwnd] = win

    def remove_window(self, hwnd: int) -> None:
        self._windows.pop(hwnd, None)

    def set_access_denied(self, hwnd: int, denied: bool = True) -> None:
        if denied:
            self._access_denied_hwnds.add(hwnd)
        else:
            self._access_denied_hwnds.discard(hwnd)

    def update_window(self, hwnd: int, **changes: Any) -> WindowInfo:
        win = self._windows[hwnd]
        updated = replace(win, **changes)
        if "rect" in changes and "visible_rect" not in changes:
            updated = replace(updated, visible_rect=updated.frame_margins.shrink(updated.rect))
        if "rect" in changes and "client_rect" not in changes:
            updated = replace(updated, client_rect=updated.client_margins.shrink(updated.rect))
        self._windows[hwnd] = updated
        return updated

    def set_window_client_size(self, hwnd: int, width: int, height: int) -> WindowInfo:
        """Simulate the capture application resizing its own client area."""
        win = self._windows[hwnd]
        cur_client = win.client_rect or win.client_margins.shrink(win.rect)
        new_client = Rect(cur_client.x, cur_client.y, width, height)
        new_outer = win.client_margins.expand(new_client)
        updated = replace(
            win,
            rect=new_outer,
            visible_rect=win.frame_margins.shrink(new_outer),
            client_rect=new_client,
        )
        self._windows[hwnd] = updated
        return updated


class Win32WindowBackend(WindowBackend):
    """Windows Win32 ctypes backend (stdlib-only, Per-Monitor V2 DPI aware).

    All Windows DLL loads and ctypes bindings are isolated inside initialization
    so importing this module remains completely safe on Linux/WSL. When dry_run=True,
    mutating Win32 APIs (SetWindowPos, ShowWindow, SetWindowPlacement) are NOT bound.
    """

    def __init__(self, *, dry_run: bool = False, hung_timeout_ms: int = 250) -> None:
        super().__init__(dry_run=dry_run)
        if sys.platform != "win32":
            raise WindowBackendError(
                f"Win32WindowBackend requires Windows (win32), current platform is {sys.platform!r}"
            )
        self._hung_timeout_ms = max(50, int(hung_timeout_ms))
        self._mutators_bound = False
        self._bind_win32(bind_mutators=not dry_run)
        self._enable_dpi_awareness()

    def _bind_win32(self, *, bind_mutators: bool) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", RECT),
                ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", ctypes.c_wchar * 32),
            ]

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("DeviceName", ctypes.c_wchar * 32),
                ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", wintypes.DWORD),
                ("DeviceID", ctypes.c_wchar * 128),
                ("DeviceKey", ctypes.c_wchar * 128),
            ]

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND),
                ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND),
                ("hwndCaret", wintypes.HWND),
                ("rcCaret", RECT),
            ]

        class WINDOWPLACEMENT(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT),
                ("flags", wintypes.UINT),
                ("showCmd", wintypes.UINT),
                ("ptMinPosition", POINT),
                ("ptMaxPosition", POINT),
                ("rcNormalPosition", RECT),
            ]

        self._RECT = RECT
        self._POINT = POINT
        self._FILETIME = FILETIME
        self._MONITORINFOEXW = MONITORINFOEXW
        self._DISPLAY_DEVICEW = DISPLAY_DEVICEW
        self._GUITHREADINFO = GUITHREADINFO
        self._WINDOWPLACEMENT = WINDOWPLACEMENT

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        dwmapi = None
        shcore = None
        try:
            dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        except OSError:
            dwmapi = None
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
        except OSError:
            shcore = None

        self._user32 = user32
        self._kernel32 = kernel32
        self._dwmapi = dwmapi
        self._shcore = shcore

        # Callback prototypes (pointer-sized LPARAM)
        self._MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(RECT),
            ctypes.c_ssize_t,
        )
        self._WNDENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HWND,
            ctypes.c_ssize_t,
        )

        # Read-only User32 signatures
        user32.EnumDisplayMonitors.argtypes = [
            wintypes.HDC,
            ctypes.POINTER(RECT),
            self._MONITORENUMPROC,
            ctypes.c_ssize_t,
        ]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL

        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL

        user32.EnumDisplayDevicesW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(DISPLAY_DEVICEW),
            wintypes.DWORD,
        ]
        user32.EnumDisplayDevicesW.restype = wintypes.BOOL

        user32.EnumWindows.argtypes = [self._WNDENUMPROC, ctypes.c_ssize_t]
        user32.EnumWindows.restype = wintypes.BOOL

        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL

        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL

        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL

        user32.IsZoomed.argtypes = [wintypes.HWND]
        user32.IsZoomed.restype = wintypes.BOOL

        user32.IsHungAppWindow.argtypes = [wintypes.HWND]
        user32.IsHungAppWindow.restype = wintypes.BOOL

        user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetWindow.restype = wintypes.HWND

        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int

        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL

        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        user32.GetClientRect.restype = wintypes.BOOL

        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        user32.ClientToScreen.restype = wintypes.BOOL

        user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        user32.GetWindowPlacement.restype = wintypes.BOOL

        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
        user32.GetGUIThreadInfo.restype = wintypes.BOOL

        if hasattr(user32, "GetWindowLongPtrW"):
            self._get_window_long = user32.GetWindowLongPtrW
            self._get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
            self._get_window_long.restype = ctypes.c_ssize_t
        else:
            self._get_window_long = user32.GetWindowLongW
            self._get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
            self._get_window_long.restype = ctypes.c_long

        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

        if hasattr(user32, "GetDpiForWindow"):
            user32.GetDpiForWindow.argtypes = [wintypes.HWND]
            user32.GetDpiForWindow.restype = wintypes.UINT

        # Mutating User32 entrypoints are ONLY bound when bind_mutators is True (dry-run barrier).
        self._fn_show_window: Any = None
        self._fn_set_window_pos: Any = None
        self._fn_set_window_placement: Any = None
        if bind_mutators:
            fn_show = user32.ShowWindow
            fn_show.argtypes = [wintypes.HWND, ctypes.c_int]
            fn_show.restype = wintypes.BOOL

            fn_pos = user32.SetWindowPos
            fn_pos.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            fn_pos.restype = wintypes.BOOL

            fn_place = user32.SetWindowPlacement
            fn_place.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
            fn_place.restype = wintypes.BOOL

            self._fn_show_window = fn_show
            self._fn_set_window_pos = fn_pos
            self._fn_set_window_placement = fn_place
            self._mutators_bound = True

        # Kernel32 signatures
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE

        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        if dwmapi is not None:
            dwmapi.DwmGetWindowAttribute.argtypes = [
                wintypes.HWND,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

        if shcore is not None and hasattr(shcore, "GetDpiForMonitor"):
            shcore.GetDpiForMonitor.argtypes = [
                wintypes.HMONITOR,
                ctypes.c_int,
                ctypes.POINTER(wintypes.UINT),
                ctypes.POINTER(wintypes.UINT),
            ]
            shcore.GetDpiForMonitor.restype = ctypes.c_long

    def _enable_dpi_awareness(self) -> None:
        ctypes = self._ctypes
        # 1. Per-Monitor V2 (-4)
        try:
            fn = self._user32.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = self._wintypes.BOOL
            if fn(ctypes.c_void_p(-4)):
                return
        except (AttributeError, OSError):
            pass
        # 2. Per-Monitor V1 (2)
        if self._shcore is not None:
            try:
                fn = self._shcore.SetProcessDpiAwareness
                fn.argtypes = [ctypes.c_int]
                fn.restype = ctypes.c_long
                fn(2)
                return
            except (AttributeError, OSError):
                pass
        # 3. System DPI aware fallback
        try:
            fn = self._user32.SetProcessDPIAware
            fn.argtypes = []
            fn.restype = self._wintypes.BOOL
            fn()
        except (AttributeError, OSError):
            pass

    @staticmethod
    def _rect_from_win32(rc: Any) -> Rect:
        return Rect(
            x=int(rc.left),
            y=int(rc.top),
            width=max(0, int(rc.right - rc.left)),
            height=max(0, int(rc.bottom - rc.top)),
        )

    def _query_monitor_friendly_name(self, device_name: str) -> str:
        dd = self._DISPLAY_DEVICEW()
        dd.cb = self._ctypes.sizeof(dd)
        try:
            if self._user32.EnumDisplayDevicesW(device_name, 0, self._ctypes.byref(dd), 0):
                return str(dd.DeviceString).strip()
        except OSError:
            pass
        return ""

    def list_monitors(self) -> list[MonitorInfo]:
        ctypes = self._ctypes
        wintypes = self._wintypes
        monitors: list[MonitorInfo] = []
        idx_counter = [0]

        def _cb(hmon: int, _hdc: int, _lprect: Any, _lparam: int) -> bool:
            info = self._MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(info)
            if not self._user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                return True
            bounds = self._rect_from_win32(info.rcMonitor)
            work = self._rect_from_win32(info.rcWork)
            primary = bool(info.dwFlags & 0x00000001)  # MONITORINFOF_PRIMARY
            device_id = str(info.szDevice).strip() or f"DISPLAY{idx_counter[0] + 1}"
            dpi_val: int | None = None
            if self._shcore is not None and hasattr(self._shcore, "GetDpiForMonitor"):
                dx = wintypes.UINT(0)
                dy = wintypes.UINT(0)
                if self._shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value > 0:
                    dpi_val = int(dx.value)
            friendly = self._query_monitor_friendly_name(device_id)
            monitors.append(
                MonitorInfo(
                    id=device_id,
                    index=idx_counter[0],
                    primary=primary,
                    bounds=bounds,
                    work_area=work,
                    dpi=dpi_val,
                    friendly_name=friendly,
                )
            )
            idx_counter[0] += 1
            return True

        cb_ref = self._MONITORENUMPROC(_cb)
        if not self._user32.EnumDisplayMonitors(None, None, cb_ref, 0):
            err = ctypes.get_last_error()
            raise WindowBackendError(f"EnumDisplayMonitors failed (win32 error {err})")
        return monitors

    def _get_process_metadata(self, pid: int) -> tuple[str, int | None]:
        if pid <= 0:
            return ("", None)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not hproc:
            return ("", None)
        try:
            proc_name = ""
            buf_len = self._wintypes.DWORD(1024)
            buf = self._ctypes.create_unicode_buffer(1024)
            if self._kernel32.QueryFullProcessImageNameW(hproc, 0, buf, self._ctypes.byref(buf_len)):
                full_path = buf.value
                sep_idx = max(full_path.rfind("\\"), full_path.rfind("/"))
                proc_name = full_path[sep_idx + 1 :] if sep_idx >= 0 else full_path

            create_time: int | None = None
            ct = self._FILETIME()
            et = self._FILETIME()
            kt = self._FILETIME()
            ut = self._FILETIME()
            if self._kernel32.GetProcessTimes(
                hproc,
                self._ctypes.byref(ct),
                self._ctypes.byref(et),
                self._ctypes.byref(kt),
                self._ctypes.byref(ut),
            ):
                create_time = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
            return (proc_name, create_time)
        finally:
            self._kernel32.CloseHandle(hproc)

    def _is_hung(self, hwnd: int, *, deep_probe: bool = False) -> bool:
        if self._user32.IsHungAppWindow(hwnd):
            return True
        if not deep_probe:
            return False
        WM_NULL = 0x0000
        SMTO_BLOCK = 0x0001
        SMTO_ABORTIFHUNG = 0x0002
        result = self._ctypes.c_size_t(0)
        ok = self._user32.SendMessageTimeoutW(
            hwnd,
            WM_NULL,
            0,
            0,
            SMTO_BLOCK | SMTO_ABORTIFHUNG,
            self._hung_timeout_ms,
            self._ctypes.byref(result),
        )
        return ok == 0

    def _is_user_dragging(self, hwnd: int, tid: int) -> bool:
        if tid <= 0:
            return False
        gti = self._GUITHREADINFO()
        gti.cbSize = self._ctypes.sizeof(gti)
        if not self._user32.GetGUIThreadInfo(tid, self._ctypes.byref(gti)):
            return False
        GUI_INMOVESIZE = 0x00000002
        hwnd_move = int(gti.hwndMoveSize or 0)
        if hwnd_move == int(hwnd):
            return True
        if (gti.flags & GUI_INMOVESIZE) and int(gti.hwndActive or 0) == int(hwnd):
            return True
        return False

    def _inspect_window(self, hwnd: int, *, deep_hung_probe: bool = False) -> WindowInfo | None:
        ctypes = self._ctypes
        if not self._user32.IsWindow(hwnd):
            return None

        is_visible = bool(self._user32.IsWindowVisible(hwnd))
        is_hung = self._is_hung(hwnd, deep_probe=deep_hung_probe)

        title = ""
        if not is_hung:
            length = self._user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                self._user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value

        cls_buf = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, cls_buf, 256)
        class_name = cls_buf.value

        pid_val = self._wintypes.DWORD(0)
        tid = int(self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val)))
        pid = int(pid_val.value)
        process_name, process_create_time = self._get_process_metadata(pid)

        rc = self._RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        outer_rect = self._rect_from_win32(rc)

        is_minimized = bool(self._user32.IsIconic(hwnd))
        is_maximized = bool(self._user32.IsZoomed(hwnd))

        # Window placement (normal_rect)
        normal_rect: Rect | None = None
        wp = self._WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(wp)
        if self._user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            nr = self._rect_from_win32(wp.rcNormalPosition)
            if nr.width > 0 and nr.height > 0:
                normal_rect = nr

        # DWM cloaked + extended frame bounds
        is_cloaked = False
        visible_rect = outer_rect
        frame_margins = FrameMargins()
        if self._dwmapi is not None:
            cloaked = self._wintypes.DWORD(0)
            DWMWA_CLOAKED = 14
            if (
                self._dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    DWMWA_CLOAKED,
                    ctypes.byref(cloaked),
                    ctypes.sizeof(cloaked),
                )
                == 0
            ):
                is_cloaked = bool(cloaked.value != 0)

            if not is_minimized:
                ext_rc = self._RECT()
                DWMWA_EXTENDED_FRAME_BOUNDS = 9
                hr = self._dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    DWMWA_EXTENDED_FRAME_BOUNDS,
                    ctypes.byref(ext_rc),
                    ctypes.sizeof(ext_rc),
                )
                if hr == 0:
                    vis = self._rect_from_win32(ext_rc)
                    if vis.width > 0 and vis.height > 0:
                        left_m = max(0, vis.x - outer_rect.x)
                        top_m = max(0, vis.y - outer_rect.y)
                        right_m = max(0, outer_rect.right - vis.right)
                        bottom_m = max(0, outer_rect.bottom - vis.bottom)
                        # Guard against nonsensical DWM insets (> 64 px) on offscreen/special frames
                        if max(left_m, top_m, right_m, bottom_m) <= 64:
                            visible_rect = vis
                            frame_margins = FrameMargins(
                                left=left_m,
                                top=top_m,
                                right=right_m,
                                bottom=bottom_m,
                            )

        # Client area in screen coordinates
        client_rect: Rect | None = None
        client_margins = FrameMargins()
        if not is_minimized:
            cli_rc = self._RECT()
            if self._user32.GetClientRect(hwnd, ctypes.byref(cli_rc)):
                pt = self._POINT(cli_rc.left, cli_rc.top)
                if self._user32.ClientToScreen(hwnd, ctypes.byref(pt)):
                    cw = max(0, int(cli_rc.right - cli_rc.left))
                    ch = max(0, int(cli_rc.bottom - cli_rc.top))
                    if cw > 0 and ch > 0:
                        client_rect = Rect(x=int(pt.x), y=int(pt.y), width=cw, height=ch)
                        client_margins = FrameMargins(
                            left=max(0, client_rect.x - outer_rect.x),
                            top=max(0, client_rect.y - outer_rect.y),
                            right=max(0, outer_rect.right - client_rect.right),
                            bottom=max(0, outer_rect.bottom - client_rect.bottom),
                        )

        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        ex_style = int(self._get_window_long(hwnd, GWL_EXSTYLE))
        topmost = bool(ex_style & WS_EX_TOPMOST)
        is_tool_window = bool(ex_style & WS_EX_TOOLWINDOW)

        GW_OWNER = 4
        owner_hwnd = self._user32.GetWindow(hwnd, GW_OWNER)
        is_owned = bool(owner_hwnd)

        dragging = self._is_user_dragging(hwnd, tid)

        dpi_val: int | None = None
        if hasattr(self._user32, "GetDpiForWindow"):
            d = int(self._user32.GetDpiForWindow(hwnd))
            if d > 0:
                dpi_val = d

        return WindowInfo(
            hwnd=int(hwnd),
            title=title,
            class_name=class_name,
            process_name=process_name,
            pid=pid,
            rect=outer_rect,
            visible_rect=visible_rect,
            client_rect=client_rect,
            frame_margins=frame_margins,
            client_margins=client_margins,
            is_minimized=is_minimized,
            is_maximized=is_maximized,
            is_visible=is_visible,
            is_user_dragging=dragging,
            topmost=topmost,
            is_hung=is_hung,
            is_cloaked=is_cloaked,
            is_tool_window=is_tool_window,
            is_owned=is_owned,
            normal_rect=normal_rect,
            process_create_time=process_create_time,
            dpi=dpi_val,
        )

    def list_windows(self, *, include_invisible: bool = False) -> list[WindowInfo]:
        windows: list[WindowInfo] = []

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not include_invisible and not self._user32.IsWindowVisible(hwnd):
                return True
            info = self._inspect_window(hwnd, deep_hung_probe=False)
            if info is not None:
                windows.append(info)
            return True

        cb_ref = self._WNDENUMPROC(_cb)
        if not self._user32.EnumWindows(cb_ref, 0):
            err = self._ctypes.get_last_error()
            raise WindowBackendError(f"EnumWindows failed (win32 error {err})")
        return windows

    def get_window(self, hwnd: int) -> WindowInfo | None:
        return self._inspect_window(hwnd, deep_hung_probe=True)

    @staticmethod
    def _error_result(op: str, hwnd: int, err: int) -> BackendActionResult:
        if err == 5:  # ERROR_ACCESS_DENIED
            return BackendActionResult(
                ok=False,
                mutated=False,
                error_code=5,
                is_access_denied=True,
                detail=(
                    f"{op} failed for hwnd=0x{hwnd:X} with ERROR_ACCESS_DENIED (5): "
                    "possible UIPI/elevation mismatch — run capture-agent with matching elevation"
                ),
            )
        return BackendActionResult(
            ok=False,
            mutated=False,
            error_code=err,
            detail=f"{op} failed for hwnd=0x{hwnd:X} (win32 error {err})",
        )

    def move_window(self, plan: MovePlan) -> BackendActionResult:
        if self.dry_run or not self._mutators_bound or self._fn_set_window_pos is None:
            return BackendActionResult(
                ok=True,
                mutated=False,
                detail=f"dry-run barrier: Win32 SetWindowPos unavailable/suppressed for hwnd=0x{plan.hwnd:X}",
            )
        hwnd = plan.hwnd
        if not self._user32.IsWindow(hwnd):
            return BackendActionResult(ok=False, mutated=False, detail=f"hwnd=0x{hwnd:X} is no longer valid")
        if self._is_hung(hwnd, deep_probe=True):
            return BackendActionResult(ok=False, mutated=False, detail=f"hwnd=0x{hwnd:X} is hung; skipping move")

        pid_val = self._wintypes.DWORD(0)
        tid = int(self._user32.GetWindowThreadProcessId(hwnd, self._ctypes.byref(pid_val)))
        if self._is_user_dragging(hwnd, tid):
            return BackendActionResult(ok=False, mutated=False, detail=f"hwnd=0x{hwnd:X} is currently being dragged")

        if self._user32.IsZoomed(hwnd):
            if not plan.restore_if_maximized:
                return BackendActionResult(
                    ok=False,
                    mutated=False,
                    detail=f"hwnd=0x{hwnd:X} is maximized and restore_if_maximized=false",
                )
            # SW_SHOWNOACTIVATE (4) restores from maximized without stealing keyboard focus
            SW_SHOWNOACTIVATE = 4
            assert self._fn_show_window is not None
            self._fn_show_window(hwnd, SW_SHOWNOACTIVATE)

        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_NOOWNERZORDER = 0x0200

        flags = SWP_NOACTIVATE | SWP_NOOWNERZORDER
        if plan.topmost is None:
            flags |= SWP_NOZORDER
            insert_after = self._wintypes.HWND(0)
        elif plan.topmost:
            insert_after = self._wintypes.HWND(-1)  # HWND_TOPMOST
        else:
            insert_after = self._wintypes.HWND(-2)  # HWND_NOTOPMOST

        r = plan.apply_rect
        ok = self._fn_set_window_pos(hwnd, insert_after, r.x, r.y, r.width, r.height, flags)
        if not ok:
            return self._error_result("SetWindowPos", hwnd, self._ctypes.get_last_error())
        return BackendActionResult(
            ok=True,
            mutated=True,
            detail=f"SetWindowPos applied to hwnd=0x{hwnd:X}: {r.format_short()}",
        )

    def restore_window(self, snapshot: WindowSnapshot) -> BackendActionResult:
        if self.dry_run or not self._mutators_bound or self._fn_set_window_pos is None:
            return BackendActionResult(
                ok=True,
                mutated=False,
                detail=f"dry-run barrier: Win32 restore unavailable/suppressed for hwnd=0x{snapshot.hwnd:X}",
            )
        hwnd = snapshot.hwnd
        live = self._inspect_window(hwnd, deep_hung_probe=True)
        if live is None:
            return BackendActionResult(ok=False, mutated=False, detail=f"RESTORE_SKIP_MISSING: hwnd=0x{hwnd:X}")

        id_ok, id_detail = verify_snapshot_identity(snapshot, live)
        if not id_ok:
            return BackendActionResult(ok=False, mutated=False, detail=id_detail)

        if live.is_hung:
            return BackendActionResult(ok=False, mutated=False, detail=f"hwnd=0x{hwnd:X} is hung; skipping restore")

        SW_SHOWNOACTIVATE = 4
        SW_SHOWMAXIMIZED = 3
        SW_SHOWMINNOACTIVE = 7

        if self._fn_set_window_placement is not None and snapshot.normal_rect is not None:
            wp = self._WINDOWPLACEMENT()
            wp.length = self._ctypes.sizeof(wp)
            if self._user32.GetWindowPlacement(hwnd, self._ctypes.byref(wp)):
                nr = snapshot.normal_rect
                wp.rcNormalPosition.left = nr.x
                wp.rcNormalPosition.top = nr.y
                wp.rcNormalPosition.right = nr.right
                wp.rcNormalPosition.bottom = nr.bottom
                if snapshot.is_maximized:
                    wp.showCmd = SW_SHOWMAXIMIZED
                elif snapshot.is_minimized:
                    wp.showCmd = SW_SHOWMINNOACTIVE
                else:
                    wp.showCmd = SW_SHOWNOACTIVATE
                if not self._fn_set_window_placement(hwnd, self._ctypes.byref(wp)):
                    return self._error_result("SetWindowPlacement", hwnd, self._ctypes.get_last_error())
        else:
            if (live.is_maximized or live.is_minimized) and self._fn_show_window is not None:
                self._fn_show_window(hwnd, SW_SHOWNOACTIVATE)

        SWP_NOACTIVATE = 0x0010
        SWP_NOOWNERZORDER = 0x0200
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        insert_after = self._wintypes.HWND(-1 if snapshot.topmost else -2)
        if snapshot.is_maximized or snapshot.is_minimized:
            # Placement already restored showCmd/normal rect; only restore topmost Z-order without moving
            ok = self._fn_set_window_pos(
                hwnd,
                insert_after,
                0,
                0,
                0,
                0,
                SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_NOMOVE | SWP_NOSIZE,
            )
            if not ok:
                return self._error_result("SetWindowPos(restore z-order)", hwnd, self._ctypes.get_last_error())
            if snapshot.normal_rect is None and self._fn_show_window is not None:
                self._fn_show_window(hwnd, SW_SHOWMAXIMIZED if snapshot.is_maximized else SW_SHOWMINNOACTIVE)
        else:
            r = snapshot.rect
            ok = self._fn_set_window_pos(
                hwnd,
                insert_after,
                r.x,
                r.y,
                r.width,
                r.height,
                SWP_NOACTIVATE | SWP_NOOWNERZORDER,
            )
            if not ok:
                return self._error_result("SetWindowPos(restore)", hwnd, self._ctypes.get_last_error())

        return BackendActionResult(
            ok=True,
            mutated=True,
            detail=f"restored hwnd=0x{hwnd:X} to {snapshot.rect.format_short()}",
        )
