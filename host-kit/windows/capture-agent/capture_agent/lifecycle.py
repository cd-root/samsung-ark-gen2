"""PID-file lifecycle management, process-identity verification, and graceful stop signaling."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any, Literal

PidState = Literal["absent", "corrupt", "stale_dead", "identity_mismatch", "running"]
StopStatus = Literal[
    "NOT_RUNNING",
    "CLEANED_STALE",
    "IDENTITY_MISMATCH",
    "STOPPED_GRACEFULLY",
    "GRACEFUL_TIMEOUT",
    "FORCE_KILLED",
    "FORCE_KILL_FAILED",
]


class AgentAlreadyRunningError(RuntimeError):
    """Raised when a live verified capture-agent instance already owns the PID file."""


@dataclass(frozen=True)
class ProcessIdentity:
    """Observable OS identity of a running process."""

    pid: int
    create_time: int | None
    exe: str
    cmdline: str = ""


@dataclass(frozen=True)
class PidRecord:
    """Structured JSON payload stored in the agent PID file."""

    pid: int
    create_time: int | None
    exe: str
    cmdline: str
    started_at: str
    config_path: str | None = None
    stop_file: str | None = None
    agent: str = "ark-capture-agent"
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "create_time": self.create_time,
            "exe": self.exe,
            "cmdline": self.cmdline,
            "started_at": self.started_at,
            "config_path": self.config_path,
            "stop_file": self.stop_file,
            "agent": self.agent,
            "dry_run": self.dry_run,
        }


@dataclass(frozen=True)
class PidCheckResult:
    status: PidState
    record: PidRecord | None
    live: ProcessIdentity | None
    detail: str


@dataclass(frozen=True)
class StopResult:
    ok: bool
    status: StopStatus
    killed: bool
    detail: str


def _normalize_exe_name(path_or_name: str) -> str:
    if not path_or_name:
        return ""
    sep = max(path_or_name.rfind("\\"), path_or_name.rfind("/"))
    base = path_or_name[sep + 1 :] if sep >= 0 else path_or_name
    base = base.strip().casefold()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def identities_match(
    recorded: PidRecord,
    live: ProcessIdentity,
    *,
    create_time_tolerance: int = 0,
) -> tuple[bool, str]:
    """Verify live process matches recorded PID, creation time, executable, and command line."""
    if live.pid != recorded.pid:
        return (False, f"pid mismatch ({live.pid} != {recorded.pid})")

    if recorded.create_time is not None:
        if live.create_time is None:
            return (False, "live process creation time unavailable; refusing unverified match")
        if abs(live.create_time - recorded.create_time) > create_time_tolerance:
            return (
                False,
                f"create_time mismatch ({live.create_time} != {recorded.create_time}; PID reused)",
            )

    rec_exe = _normalize_exe_name(recorded.exe)
    live_exe = _normalize_exe_name(live.exe)
    if rec_exe and live_exe and rec_exe != live_exe:
        return (False, f"executable mismatch ({live_exe!r} != {rec_exe!r}; PID reused)")
    if rec_exe and not live_exe:
        return (False, "live executable name unavailable; refusing unverified match")

    if recorded.cmdline and live.cmdline:
        lower_cmd = live.cmdline.casefold()
        if "capture_agent" not in lower_cmd and "ark_capture_agent" not in lower_cmd:
            return (False, f"command line does not reference capture-agent ({live.cmdline!r})")

    return (True, "process identity verified")


class ProcessInspector(ABC):
    """Abstract OS process inspection and termination interface."""

    @abstractmethod
    def current_identity(self) -> ProcessIdentity:
        """Return identity of the current Python process."""

    @abstractmethod
    def inspect_pid(self, pid: int) -> ProcessIdentity | None:
        """Return ProcessIdentity for pid if running, or None if not alive."""

    @abstractmethod
    def terminate_pid(self, pid: int) -> bool:
        """Force-terminate pid (called only after explicit identity verification)."""


class FakeProcessInspector(ProcessInspector):
    """Deterministic in-memory process inspector for unit tests (S-13)."""

    def __init__(
        self,
        *,
        current: ProcessIdentity | None = None,
        processes: dict[int, ProcessIdentity] | None = None,
        on_stop_poll: Callable[[int], None] | None = None,
    ) -> None:
        self._current = current or ProcessIdentity(
            pid=9999,
            create_time=5000,
            exe="python.exe",
            cmdline="python.exe ark_capture_agent.py --config test.json",
        )
        self.processes: dict[int, ProcessIdentity] = dict(processes or {})
        self.killed_pids: list[int] = []
        self._on_stop_poll = on_stop_poll

    def current_identity(self) -> ProcessIdentity:
        return self._current

    def inspect_pid(self, pid: int) -> ProcessIdentity | None:
        if self._on_stop_poll is not None:
            self._on_stop_poll(pid)
        return self.processes.get(pid)

    def terminate_pid(self, pid: int) -> bool:
        self.killed_pids.append(pid)
        return self.processes.pop(pid, None) is not None


class LiveProcessInspector(ProcessInspector):
    """OS-backed process inspector supporting Windows (Win32 ctypes) and Linux (/proc)."""

    def __init__(self) -> None:
        self._win32_ready = False
        if sys.platform == "win32":
            self._init_win32()

    def _init_win32(self) -> None:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._FILETIME = FILETIME

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
            ctypes.POINTER(FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        self._kernel32 = kernel32
        self._win32_ready = True

    def _win32_handle_times(self, hproc: int) -> int | None:
        ct = self._FILETIME()
        et = self._FILETIME()
        kt = self._FILETIME()
        ut = self._FILETIME()
        ok = self._kernel32.GetProcessTimes(
            hproc,
            self._ctypes.byref(ct),
            self._ctypes.byref(et),
            self._ctypes.byref(kt),
            self._ctypes.byref(ut),
        )
        if not ok:
            return None
        return (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)

    def _win32_handle_exe(self, hproc: int) -> str:
        buf_len = self._wintypes.DWORD(1024)
        buf = self._ctypes.create_unicode_buffer(1024)
        if self._kernel32.QueryFullProcessImageNameW(hproc, 0, buf, self._ctypes.byref(buf_len)):
            return buf.value
        return ""

    @staticmethod
    def _linux_inspect_pid(pid: int) -> ProcessIdentity | None:
        proc_dir = Path("/proc") / str(pid)
        if not proc_dir.is_dir():
            return None
        try:
            stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        rparen = stat_text.rfind(")")
        if rparen < 0:
            return None
        fields = stat_text[rparen + 2 :].split()
        if len(fields) < 20:
            return None
        state = fields[0]
        if state == "Z":
            return None
        try:
            start_ticks = int(fields[19])
        except ValueError:
            start_ticks = None

        exe = ""
        try:
            exe = os.readlink(str(proc_dir / "exe"))
        except OSError:
            pass

        cmdline = ""
        try:
            raw_cmd = (proc_dir / "cmdline").read_bytes()
            cmdline = " ".join(part.decode("utf-8", errors="replace") for part in raw_cmd.split(b"\x00") if part)
        except OSError:
            pass
        if not exe and cmdline:
            exe = cmdline.split()[0]
        return ProcessIdentity(pid=pid, create_time=start_ticks, exe=exe, cmdline=cmdline)

    def current_identity(self) -> ProcessIdentity:
        pid = os.getpid()
        cmdline = " ".join(sys.argv)
        if self._win32_ready:
            hcur = self._kernel32.GetCurrentProcess()
            ct = self._win32_handle_times(hcur)
            exe = self._win32_handle_exe(hcur) or sys.executable
            return ProcessIdentity(pid=pid, create_time=ct, exe=exe, cmdline=cmdline)
        inspected = self._linux_inspect_pid(pid)
        if inspected is not None:
            return ProcessIdentity(
                pid=pid,
                create_time=inspected.create_time,
                exe=inspected.exe or sys.executable,
                cmdline=inspected.cmdline or cmdline,
            )
        return ProcessIdentity(pid=pid, create_time=None, exe=sys.executable, cmdline=cmdline)

    def inspect_pid(self, pid: int) -> ProcessIdentity | None:
        if pid <= 0:
            return None
        if self._win32_ready:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            hproc = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not hproc:
                return None
            try:
                code = self._wintypes.DWORD(0)
                if self._kernel32.GetExitCodeProcess(hproc, self._ctypes.byref(code)):
                    if int(code.value) != STILL_ACTIVE:
                        return None
                ct = self._win32_handle_times(hproc)
                exe = self._win32_handle_exe(hproc)
                return ProcessIdentity(pid=pid, create_time=ct, exe=exe, cmdline="")
            finally:
                self._kernel32.CloseHandle(hproc)
        return self._linux_inspect_pid(pid)

    def terminate_pid(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if self._win32_ready:
            PROCESS_TERMINATE = 0x0001
            hproc = self._kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if not hproc:
                return False
            try:
                return bool(self._kernel32.TerminateProcess(hproc, 1))
            finally:
                self._kernel32.CloseHandle(hproc)
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except OSError:
            return False


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_pid_file(pid_file: Path) -> PidRecord | None:
    """Read a UTF-8 (or UTF-8-BOM) JSON PID file; returns None if missing or malformed."""
    if not pid_file.exists():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return None
    ct = data.get("create_time")
    if ct is not None and (isinstance(ct, bool) or not isinstance(ct, int)):
        return None
    exe = data.get("exe", "")
    if not isinstance(exe, str):
        exe = ""
    cmdline = data.get("cmdline", "")
    if not isinstance(cmdline, str):
        cmdline = ""
    started_at = data.get("started_at", "")
    if not isinstance(started_at, str):
        started_at = ""
    cfg_path = data.get("config_path")
    if cfg_path is not None and not isinstance(cfg_path, str):
        cfg_path = None
    stop_path = data.get("stop_file")
    if stop_path is not None and not isinstance(stop_path, str):
        stop_path = None
    agent_name = data.get("agent", "ark-capture-agent")
    if not isinstance(agent_name, str):
        agent_name = "ark-capture-agent"
    dry_run = bool(data.get("dry_run", False))
    return PidRecord(
        pid=pid,
        create_time=ct,
        exe=exe,
        cmdline=cmdline,
        started_at=started_at,
        config_path=cfg_path,
        stop_file=stop_path,
        agent=agent_name,
        dry_run=dry_run,
    )


def check_pid_status(
    pid_file: Path,
    inspector: ProcessInspector,
    *,
    create_time_tolerance: int = 0,
) -> PidCheckResult:
    """Inspect a PID file against live OS process identity."""
    if not pid_file.exists():
        return PidCheckResult("absent", None, None, f"PID file not found: {pid_file}")
    record = read_pid_file(pid_file)
    if record is None:
        return PidCheckResult("corrupt", None, None, f"PID file is unreadable or corrupt: {pid_file}")

    live = inspector.inspect_pid(record.pid)
    if live is None:
        return PidCheckResult("stale_dead", record, None, f"PID {record.pid} is no longer running (stale PID file)")

    matched, detail = identities_match(record, live, create_time_tolerance=create_time_tolerance)
    if not matched:
        return PidCheckResult("identity_mismatch", record, live, f"PID {record.pid} identity mismatch: {detail}")
    return PidCheckResult("running", record, live, f"PID {record.pid} is running ({detail})")


def acquire_pid_file(
    pid_file: Path,
    stop_file: Path | None,
    config_path: Path | None,
    inspector: ProcessInspector,
    *,
    dry_run: bool = False,
) -> PidRecord:
    """Atomically claim pid_file after checking for an already-running verified instance."""
    cur = inspector.current_identity()
    check = check_pid_status(pid_file, inspector)
    if check.status == "running" and check.record is not None and check.record.pid != cur.pid:
        raise AgentAlreadyRunningError(
            f"ALREADY_RUNNING: capture-agent PID {check.record.pid} is already active ({pid_file})"
        )

    if stop_file is not None and stop_file.exists():
        try:
            stop_file.unlink()
        except OSError:
            pass

    record = PidRecord(
        pid=cur.pid,
        create_time=cur.create_time,
        exe=cur.exe,
        cmdline=cur.cmdline,
        started_at=datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        config_path=str(config_path) if config_path is not None else None,
        stop_file=str(stop_file) if stop_file is not None else None,
        dry_run=dry_run,
    )
    _atomic_write_text(pid_file, json.dumps(record.to_dict(), indent=2) + "\n")
    return record


def release_pid_file(
    pid_file: Path | None,
    stop_file: Path | None,
    inspector: ProcessInspector,
) -> bool:
    """Remove pid_file only if it still belongs to the current process, and clean stop_file."""
    removed = False
    cur = inspector.current_identity()
    if pid_file is not None and pid_file.exists():
        record = read_pid_file(pid_file)
        owns_file = record is None or (
            record.pid == cur.pid
            and (record.create_time is None or cur.create_time is None or record.create_time == cur.create_time)
        )
        if owns_file:
            try:
                pid_file.unlink()
                removed = True
            except OSError:
                pass
    if stop_file is not None and stop_file.exists():
        try:
            stop_file.unlink()
        except OSError:
            pass
    return removed


def write_stop_signal(stop_file: Path, record: PidRecord) -> None:
    """Write a UTF-8 stop-flag file targeting the specific agent PID & create_time."""
    payload = {
        "action": "stop",
        "pid": record.pid,
        "create_time": record.create_time,
        "requested_at": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
    }
    _atomic_write_text(stop_file, json.dumps(payload, indent=2) + "\n")


def stop_file_targets_current_process(stop_file: Path, inspector: ProcessInspector) -> bool:
    """Return True if stop_file exists and requests shutdown of the current process."""
    if not stop_file.exists():
        return False
    cur = inspector.current_identity()
    try:
        raw = stop_file.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return True
    if not raw or raw.casefold() == "stop":
        return True
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            return int(raw) == cur.pid
        except ValueError:
            return True
    if isinstance(data, dict):
        target_pid = data.get("pid")
        if target_pid is not None and target_pid != cur.pid:
            return False
        target_ct = data.get("create_time")
        if target_ct is not None and cur.create_time is not None and target_ct != cur.create_time:
            return False
        return True
    return True


def stop_agent_by_pid_file(
    pid_file: Path,
    stop_file: Path | None,
    inspector: ProcessInspector,
    *,
    timeout_s: float = 10.0,
    force: bool = False,
    poll_s: float = 0.1,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    create_time_tolerance: int = 0,
) -> StopResult:
    """Gracefully stop a verified capture-agent via stop-file, with identity-guarded optional force kill."""
    check = check_pid_status(pid_file, inspector, create_time_tolerance=create_time_tolerance)
    if check.status == "absent":
        return StopResult(ok=True, status="NOT_RUNNING", killed=False, detail=check.detail)

    if check.status in ("stale_dead", "corrupt"):
        try:
            pid_file.unlink()
        except OSError:
            pass
        eff_stop = Path(check.record.stop_file) if (check.record and check.record.stop_file) else stop_file
        if eff_stop is not None and eff_stop.exists():
            try:
                eff_stop.unlink()
            except OSError:
                pass
        return StopResult(ok=True, status="CLEANED_STALE", killed=False, detail=f"Cleaned stale PID file: {check.detail}")

    if check.status == "identity_mismatch":
        return StopResult(
            ok=False,
            status="IDENTITY_MISMATCH",
            killed=False,
            detail=f"Refusing to stop/kill PID {check.record.pid if check.record else '?'}: {check.detail}",
        )

    assert check.record is not None
    record = check.record
    eff_stop = Path(record.stop_file) if record.stop_file else (stop_file or Path(f"{pid_file}.stop"))
    write_stop_signal(eff_stop, record)

    deadline = clock() + max(0.0, timeout_s)
    while True:
        live = inspector.inspect_pid(record.pid)
        if live is None:
            _cleanup_paths(pid_file, eff_stop)
            return StopResult(
                ok=True,
                status="STOPPED_GRACEFULLY",
                killed=False,
                detail=f"Agent PID {record.pid} exited cleanly via graceful stop signal",
            )
        matched, _ = identities_match(record, live, create_time_tolerance=create_time_tolerance)
        if not matched:
            _cleanup_paths(pid_file, eff_stop)
            return StopResult(
                ok=True,
                status="STOPPED_GRACEFULLY",
                killed=False,
                detail=f"Agent PID {record.pid} exited (OS reused PID for {live.exe})",
            )
        if clock() >= deadline:
            break
        sleeper(min(poll_s, max(0.0, deadline - clock())))

    if not force:
        return StopResult(
            ok=False,
            status="GRACEFUL_TIMEOUT",
            killed=False,
            detail=(
                f"Agent PID {record.pid} did not exit within {timeout_s:g}s graceful wait; "
                "refusing TerminateProcess without --force to protect restore-on-exit"
            ),
        )

    # Re-verify identity immediately before forced termination
    live = inspector.inspect_pid(record.pid)
    if live is None:
        _cleanup_paths(pid_file, eff_stop)
        return StopResult(ok=True, status="STOPPED_GRACEFULLY", killed=False, detail=f"Agent PID {record.pid} exited")
    matched, detail = identities_match(record, live, create_time_tolerance=create_time_tolerance)
    if not matched:
        return StopResult(
            ok=False,
            status="IDENTITY_MISMATCH",
            killed=False,
            detail=f"Identity changed before force kill; refusing to kill PID {record.pid}: {detail}",
        )

    if inspector.terminate_pid(record.pid):
        _cleanup_paths(pid_file, eff_stop)
        return StopResult(
            ok=True,
            status="FORCE_KILLED",
            killed=True,
            detail=f"Force-terminated verified agent PID {record.pid} after {timeout_s:g}s timeout",
        )
    return StopResult(
        ok=False,
        status="FORCE_KILL_FAILED",
        killed=False,
        detail=f"Failed to terminate agent PID {record.pid}",
    )


def _cleanup_paths(*paths: Path | None) -> None:
    for p in paths:
        if p is not None and p.exists():
            try:
                p.unlink()
            except OSError:
                pass
