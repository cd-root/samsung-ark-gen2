"""Polling controller, debounce/cooldown state machine, rollback, PID/stop handling, and config reload."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from pathlib import Path
import sys
import time
from typing import Any

from .config import AppConfig, ConfigError, CompanionPlacementConfig, ProbeConfig, load_config
from .device_discovery import (
    CaptureDeviceCheckResult,
    CaptureDeviceInfo,
    enumerate_windows_capture_devices,
    evaluate_capture_devices,
)
from .layout import LayoutError, build_companion_move_plan, build_move_plan, match_rule
from .lifecycle import (
    LiveProcessInspector,
    ProcessInspector,
    acquire_pid_file,
    release_pid_file,
    stop_file_targets_current_process,
)
from .logging_utils import LOGGER_NAME, configure_logging, log_event
from .models import MovePlan, ProbeReading, Rect, Resolution, WindowInfo, WindowSnapshot
from .probes import ProbeContext, ResolutionProbe, build_probe
from .window_backend import (
    WindowBackend,
    resolve_window_selector,
    verify_snapshot_identity,
)


@dataclass(frozen=True)
class TickResult:
    """Observable outcome of a single controller poll cycle."""

    tick: int
    timestamp: float
    reading: ProbeReading
    matched_rule: str | None
    action: str
    plans: tuple[MovePlan, ...] = ()
    applied_count: int = 0
    reloaded: bool = False
    detail: str = ""


def _probe_uses_window_client(probe_cfg: ProbeConfig) -> bool:
    if probe_cfg.type == "window_client":
        return True
    if probe_cfg.type == "chain":
        return any(_probe_uses_window_client(p) for p in probe_cfg.probes)
    return False


class CaptureAgentController:
    """Stateful microagent controller coordinating probes, layout rules, and window backend."""

    def __init__(
        self,
        config: AppConfig,
        backend: WindowBackend,
        *,
        probe: ResolutionProbe | None = None,
        dry_run: bool | None = None,
        restore_on_exit: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
        logger: logging.Logger | None = None,
        manage_pid_file: bool = True,
        reconfigure_logging_on_reload: bool = True,
        process_inspector: ProcessInspector | None = None,
        device_enumerator: Callable[[], list[CaptureDeviceInfo]] | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.probe: ResolutionProbe = probe if probe is not None else build_probe(config.probe)

        self._dry_run_override = dry_run
        self._restore_on_exit_override = restore_on_exit
        self._sync_dry_run_flags()

        self.clock = clock
        self.wall_clock = wall_clock
        self.sleeper = sleeper
        self.logger = logger if logger is not None else logging.getLogger(f"{LOGGER_NAME}.controller")
        self.manage_pid_file = manage_pid_file
        self.reconfigure_logging_on_reload = reconfigure_logging_on_reload
        self._process_inspector: ProcessInspector = (
            process_inspector if process_inspector is not None else LiveProcessInspector()
        )
        self._device_enumerator = device_enumerator
        self.last_device_check: CaptureDeviceCheckResult | None = None

        # Runtime state
        self._tick_count: int = 0
        self._stop_requested: bool = False
        self._last_primary_hwnd: int | None = None
        self._missing_since: float | None = None
        self._current_backoff_s: float = 0.0
        self._next_discovery_at: float = 0.0
        self._last_missing_log_at: float = 0.0
        self._last_ambiguous_hwnds: tuple[int, ...] = ()

        # Access-denied (UIPI) backoff
        self._access_denied_backoff_s: float = 0.0
        self._access_denied_until: float = 0.0

        # Debounce, cooldown, transition, user-drag / override tracking
        self._candidate_key: tuple[Any, ...] | None = None
        self._candidate_count: int = 0
        self._candidate_since: float = 0.0
        self._committed_decision_key: tuple[Any, ...] | None = None
        self._pending_decision_key: tuple[Any, ...] | None = None
        self._last_move_at: float | None = None
        self._drag_active_hwnds: set[int] = set()
        self._drag_released_at: dict[int, float] = {}
        self._last_applied_rect: dict[int, Rect] = {}
        self._override_logged_hwnds: set[int] = set()

        # Snapshots for rollback / restore-on-exit (keyed by hwnd; captured ONCE before first move)
        self._snapshots: dict[int, WindowSnapshot] = {}

        # Hot reload tracking
        self._last_reload_check_at: float = self.clock()
        self._config_fingerprint: tuple[int, int] | None = self._stat_config(config.config_path)

        # History for simulation / diagnostics
        self.planned_moves: list[MovePlan] = []
        self.applied_moves: list[MovePlan] = []
        self.history: list[TickResult] = []

        self._warn_if_client_probe_with_aspect_change()
        self.check_capture_devices()
    @property
    def dry_run(self) -> bool:
        if self._dry_run_override is not None:
            return self._dry_run_override
        return self.config.agent.dry_run

    @property
    def restore_on_exit(self) -> bool:
        if self._restore_on_exit_override is not None:
            return self._restore_on_exit_override
        return self.config.agent.restore_on_exit

    @property
    def snapshots(self) -> dict[int, WindowSnapshot]:
        return dict(self._snapshots)

    def _sync_dry_run_flags(self) -> None:
        if self.dry_run:
            self.backend.dry_run = True

    def _warn_if_client_probe_with_aspect_change(self) -> None:
        if not _probe_uses_window_client(self.config.probe):
            return
        uses_aspect_change = any(
            (r.aspect_mode or self.config.slots[r.slot].aspect_mode) in ("stretch", "fill")
            for r in self.config.rules
            if r.enabled
        )
        if uses_aspect_change:
            log_event(
                self.logger,
                logging.WARNING,
                "client_probe_aspect_warning",
                (
                    "window_client probe is configured alongside stretch/fill layout rules; "
                    "feedback-loop suppression is active, but a signal-native probe "
                    "(json_file, log_tail, window_title, or command) is recommended when available"
                ),
            )

    def check_capture_devices(self) -> CaptureDeviceCheckResult | None:
        """Run a non-invasive read-only capture-device presence check without claiming any capture pin."""
        dev_cfg = self.config.capture_device
        if not dev_cfg.enabled:
            self.last_device_check = None
            return None

        if self._device_enumerator is not None:
            raw_devices = self._device_enumerator()
            platform_supported = True
        elif sys.platform == "win32":
            raw_devices = enumerate_windows_capture_devices()
            platform_supported = True
        else:
            raw_devices = []
            platform_supported = False

        result = evaluate_capture_devices(
            raw_devices,
            dev_cfg.friendly_name_patterns,
            dev_cfg.exclude_name_patterns,
            platform_supported=platform_supported,
        )
        self.last_device_check = result

        if not platform_supported:
            return result

        if result.ignored_devices:
            log_event(
                self.logger,
                logging.INFO,
                "CAPTURE_DEVICE_IGNORED",
                "Ignoring excluded video device(s): "
                + ", ".join(d.friendly_name for d in result.ignored_devices),
                ignored=[d.friendly_name for d in result.ignored_devices],
            )

        if result.target_present:
            log_event(
                self.logger,
                logging.INFO,
                "CAPTURE_DEVICE_PRESENT",
                "Detected matching capture device(s) (read-only metadata; pin not opened): "
                + ", ".join(d.friendly_name for d in result.matched_devices),
                matched=[d.friendly_name for d in result.matched_devices],
            )
        elif dev_cfg.warn_if_absent:
            log_event(
                self.logger,
                logging.WARNING,
                "CAPTURE_DEVICE_ABSENT",
                (
                    "No capture device matching configured friendly_name_patterns is currently enumerated "
                    "(read-only check; pin not opened). Continuing safely while waiting for viewer/signal."
                ),
                patterns=[p.pattern for p in dev_cfg.friendly_name_patterns],
                other_devices=[d.friendly_name for d in result.other_devices],
            )
        return result

    @staticmethod
    def _stat_config(path: Path | None) -> tuple[int, int] | None:
        if path is None:
            return None
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def request_stop(self, reason: str = "requested") -> None:
        if not self._stop_requested:
            log_event(self.logger, logging.INFO, "STOP_REQUESTED", f"Stop requested: {reason}", reason=reason)
        self._stop_requested = True

    def _check_stop_file(self) -> bool:
        stop_file = self.config.agent.stop_file
        if not self.manage_pid_file or self.dry_run or stop_file is None:
            return False
        return stop_file_targets_current_process(stop_file, self._process_inspector)

    def should_stop(self) -> bool:
        if self._stop_requested:
            return True
        if self._check_stop_file():
            self.request_stop("graceful stop file detected")
            return True
        return False

    def write_pid_file(self) -> None:
        if not self.manage_pid_file or self.dry_run:
            return
        pid_file = self.config.agent.pid_file
        if pid_file is None:
            return
        record = acquire_pid_file(
            pid_file=pid_file,
            stop_file=self.config.agent.stop_file,
            config_path=self.config.config_path,
            inspector=self._process_inspector,
            dry_run=self.dry_run,
        )
        log_event(
            self.logger,
            logging.INFO,
            "PID_FILE_ACQUIRED",
            f"Acquired PID file {pid_file} (pid={record.pid})",
            pid=record.pid,
            create_time=record.create_time,
        )

    def cleanup_pid_files(self) -> None:
        if not self.manage_pid_file or self.dry_run:
            return
        release_pid_file(
            self.config.agent.pid_file,
            self.config.agent.stop_file,
            self._process_inspector,
        )

    def maybe_reload_config(self, now: float) -> bool:
        """Check config file mtime/size and atomically reload if valid; keep last-good on error."""
        if not self.config.agent.hot_reload or self.config.config_path is None:
            return False
        interval_s = self.config.agent.reload_check_interval_ms / 1000.0
        if (now - self._last_reload_check_at) < interval_s:
            return False
        self._last_reload_check_at = now

        fp = self._stat_config(self.config.config_path)
        if fp is None or fp == self._config_fingerprint:
            return False
        self._config_fingerprint = fp

        try:
            new_cfg = load_config(self.config.config_path)
        except ConfigError as exc:
            log_event(
                self.logger,
                logging.ERROR,
                "CONFIG_RELOAD_ERROR",
                f"Config reload rejected; retaining last-good config: {exc}",
                path=str(self.config.config_path),
            )
            return False

        old_cfg = self.config
        self.config = new_cfg
        self._sync_dry_run_flags()

        if new_cfg.probe != old_cfg.probe:
            self.probe = build_probe(new_cfg.probe)

        if self.reconfigure_logging_on_reload and new_cfg.logging != old_cfg.logging:
            configure_logging(new_cfg.logging)

        # Force re-evaluation of current signal under updated rules/slots
        self._candidate_key = None
        self._candidate_count = 0
        self._committed_decision_key = None
        self._pending_decision_key = None
        self._override_logged_hwnds.clear()
        self._access_denied_until = 0.0
        self._access_denied_backoff_s = 0.0
        self._warn_if_client_probe_with_aspect_change()
        if new_cfg.capture_device != old_cfg.capture_device:
            self.check_capture_devices()
        log_event(
            self.logger,
            logging.INFO,
            "CONFIG_RELOADED",
            f"Reloaded configuration from {new_cfg.config_path}",
            rules=len(new_cfg.rules),
            slots=len(new_cfg.slots),
        )
        return True

    def _discover_windows(self) -> tuple[dict[str, WindowInfo | None], dict[str, tuple[WindowInfo, ...]]]:
        include_invisible = any(not sel.visible_only for sel in self.config.windows.values())
        all_windows = self.backend.list_windows(include_invisible=include_invisible)
        discovered: dict[str, WindowInfo | None] = {}
        ambiguous: dict[str, tuple[WindowInfo, ...]] = {}
        for name, selector in self.config.windows.items():
            sel_res = resolve_window_selector(all_windows, selector)
            if sel_res.is_ambiguous:
                discovered[name] = None
                ambiguous[name] = sel_res.ambiguous_matches
            elif sel_res.window is not None:
                refreshed = self.backend.get_window(sel_res.window.hwnd)
                discovered[name] = refreshed if refreshed is not None else sel_res.window
            else:
                discovered[name] = None
        return discovered, ambiguous

    def _reset_debounce(self) -> None:
        self._candidate_key = None
        self._candidate_count = 0
        self._candidate_since = 0.0

    def _update_debounce(
        self,
        candidate_key: tuple[Any, ...],
        now: float,
        *,
        min_samples: int,
        min_ms: int,
        bypass: bool,
    ) -> bool:
        if bypass:
            self._candidate_key = candidate_key
            self._candidate_count = min_samples
            self._candidate_since = now
            return True

        if self._candidate_key == candidate_key:
            self._candidate_count += 1
        else:
            self._candidate_key = candidate_key
            self._candidate_count = 1
            self._candidate_since = now

        elapsed_ms = (now - self._candidate_since) * 1000.0
        return self._candidate_count >= min_samples and elapsed_ms >= (min_ms - 1e-6)

    def _capture_snapshot_if_needed(self, target_name: str, win: WindowInfo, now: float) -> None:
        existing = self._snapshots.get(win.hwnd)
        if existing is not None:
            # Never overwrite an existing pre-agent baseline for the same window/process
            same_id, _ = verify_snapshot_identity(existing, win)
            if same_id:
                return
        self._snapshots[win.hwnd] = WindowSnapshot(
            target_name=target_name,
            hwnd=win.hwnd,
            rect=win.rect,
            is_minimized=win.is_minimized,
            is_maximized=win.is_maximized,
            topmost=win.topmost,
            pid=win.pid,
            process_name=win.process_name,
            process_create_time=win.process_create_time,
            normal_rect=win.normal_rect,
            captured_at=now,
        )

    def restore_snapshots(self) -> int:
        """Restore all windows moved by this controller to their pre-agent baseline snapshots."""
        if not self._snapshots:
            return 0
        if self.dry_run:
            log_event(
                self.logger,
                logging.INFO,
                "DRY_RUN_RESTORE",
                f"[DRY-RUN] Would restore {len(self._snapshots)} window snapshot(s)",
                count=len(self._snapshots),
            )
            return 0

        restored = 0
        for snap in reversed(list(self._snapshots.values())):
            live = self.backend.get_window(snap.hwnd)
            if live is None:
                log_event(
                    self.logger,
                    logging.INFO,
                    "RESTORE_SKIP_MISSING",
                    f"Skipping restore for {snap.target_name} (hwnd=0x{snap.hwnd:X}): window closed",
                    target=snap.target_name,
                    hwnd=f"0x{snap.hwnd:X}",
                )
                continue
            id_ok, id_detail = verify_snapshot_identity(snap, live)
            if not id_ok:
                log_event(
                    self.logger,
                    logging.WARNING,
                    "RESTORE_SKIP_IDENTITY_MISMATCH",
                    id_detail,
                    target=snap.target_name,
                    hwnd=f"0x{snap.hwnd:X}",
                    expected_pid=snap.pid,
                    actual_pid=live.pid,
                )
                continue

            res = self.backend.restore_window(snap)
            if res.ok and res.mutated:
                restored += 1
                log_event(
                    self.logger,
                    logging.INFO,
                    "RESTORED",
                    f"Restored {snap.target_name} (hwnd=0x{snap.hwnd:X}) to {snap.rect.format_short()}",
                    target=snap.target_name,
                    hwnd=f"0x{snap.hwnd:X}",
                )
            else:
                log_event(
                    self.logger,
                    logging.WARNING,
                    "RESTORE_SKIPPED",
                    f"Could not restore {snap.target_name} (hwnd=0x{snap.hwnd:X}): {res.detail}",
                    target=snap.target_name,
                    hwnd=f"0x{snap.hwnd:X}",
                )
        self._snapshots.clear()
        return restored

    def _update_drag_tracking(self, windows: dict[str, WindowInfo | None], now: float) -> None:
        for win in windows.values():
            if win is None:
                continue
            if win.is_user_dragging:
                self._drag_active_hwnds.add(win.hwnd)
            elif win.hwnd in self._drag_active_hwnds:
                self._drag_active_hwnds.discard(win.hwnd)
                self._drag_released_at[win.hwnd] = now

    def _within_drag_cooldown(self, hwnd: int, now: float) -> bool:
        cooldown_ms = self.config.agent.user_drag_cooldown_ms
        if cooldown_ms <= 0:
            return False
        released_at = self._drag_released_at.get(hwnd)
        if released_at is None:
            return False
        return (now - released_at) * 1000.0 < (cooldown_ms - 1e-6)

    def _execute_slot_transition(
        self,
        *,
        tick: int,
        now: float,
        reading: ProbeReading,
        candidate_key: tuple[Any, ...],
        rule_name: str,
        slot_name: str,
        reason: str,
        primary_win: WindowInfo,
        discovered_windows: dict[str, WindowInfo | None],
        ambiguous_windows: dict[str, tuple[WindowInfo, ...]],
        source_resolution: Resolution | None,
        aspect_mode_override: Any = None,
        align_override: Any = None,
        topmost_override: bool | None = None,
        companions: tuple[CompanionPlacementConfig, ...] = (),
        bypass_cooldown: bool = False,
        reloaded: bool = False,
    ) -> TickResult:
        # 1. Active user-drag guard checked BEFORE committed no-op so mid-drag always yields explicitly.
        if self.config.agent.skip_when_user_dragging:
            if primary_win.is_user_dragging:
                if candidate_key != self._committed_decision_key:
                    self._pending_decision_key = candidate_key
                log_event(
                    self.logger,
                    logging.INFO,
                    "SKIP_USER_DRAGGING",
                    f"User is dragging primary window hwnd=0x{primary_win.hwnd:X}; yielding",
                    rule=rule_name,
                    slot=slot_name,
                )
                return TickResult(
                    tick=tick,
                    timestamp=now,
                    reading=reading,
                    matched_rule=rule_name,
                    action="deferred_drag",
                    reloaded=reloaded,
                    detail="SKIP_USER_DRAGGING: primary window is being dragged by user",
                )
            for comp in companions:
                cwin = discovered_windows.get(comp.window_name)
                if cwin is not None and cwin.is_user_dragging:
                    if candidate_key != self._committed_decision_key:
                        self._pending_decision_key = candidate_key
                    log_event(
                        self.logger,
                        logging.INFO,
                        "SKIP_USER_DRAGGING",
                        f"User is dragging companion {comp.window_name!r}; yielding",
                        rule=rule_name,
                        window=comp.window_name,
                    )
                    return TickResult(
                        tick=tick,
                        timestamp=now,
                        reading=reading,
                        matched_rule=rule_name,
                        action="deferred_drag",
                        reloaded=reloaded,
                        detail=f"SKIP_USER_DRAGGING: companion {comp.window_name!r} is being dragged",
                    )

        # 2. Transition-only / anti-fighting guard: once committed, never fight manual repositions.
        if candidate_key == self._committed_decision_key and self._pending_decision_key != candidate_key:
            last_rect = self._last_applied_rect.get(primary_win.hwnd)
            if last_rect is not None and not primary_win.rect.approx_equal(
                last_rect, tolerance_px=self.config.agent.position_tolerance_px
            ):
                if primary_win.hwnd not in self._override_logged_hwnds:
                    self._override_logged_hwnds.add(primary_win.hwnd)
                    log_event(
                        self.logger,
                        logging.INFO,
                        "USER_OVERRIDE_HOLD",
                        (
                            f"External reposition detected on hwnd=0x{primary_win.hwnd:X} "
                            f"({primary_win.rect.format_short()} != {last_rect.format_short()}); "
                            "holding user placement until next genuine signal transition"
                        ),
                        hwnd=f"0x{primary_win.hwnd:X}",
                    )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="noop",
                reloaded=reloaded,
                detail="NOOP_ALREADY_MATCHED: transition already committed",
            )

        # 3. Post-drag cooldown for pending transitions (only if drag ended very recently).
        if not bypass_cooldown and self.config.agent.skip_when_user_dragging:
            if self._within_drag_cooldown(primary_win.hwnd, now):
                self._pending_decision_key = candidate_key
                return TickResult(
                    tick=tick,
                    timestamp=now,
                    reading=reading,
                    matched_rule=rule_name,
                    action="deferred_drag",
                    reloaded=reloaded,
                    detail="USER_OVERRIDE_COOLDOWN: waiting after user drag release",
                )

        # 4. UIPI access-denied backoff guard
        if not bypass_cooldown and now < self._access_denied_until:
            self._pending_decision_key = candidate_key
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="move_failed",
                reloaded=reloaded,
                detail="UIPI_ACCESS_DENIED: backoff active",
            )

        # 5. Safe window state guards on primary: hung, cloaked, minimized, maximized-without-restore
        if primary_win.is_hung:
            self._pending_decision_key = candidate_key
            log_event(
                self.logger,
                logging.WARNING,
                "SKIP_HUNG",
                f"Primary window hwnd=0x{primary_win.hwnd:X} is hung; skipping transition to {slot_name}",
                rule=rule_name,
                slot=slot_name,
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="skipped_hung",
                reloaded=reloaded,
                detail="SKIP_HUNG: primary window is unresponsive",
            )

        if primary_win.is_cloaked:
            self._pending_decision_key = candidate_key
            log_event(
                self.logger,
                logging.INFO,
                "SKIP_CLOAKED",
                f"Primary window hwnd=0x{primary_win.hwnd:X} is DWM-cloaked; skipping transition to {slot_name}",
                rule=rule_name,
                slot=slot_name,
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="skipped_cloaked",
                reloaded=reloaded,
                detail="SKIP_CLOAKED: primary window is cloaked",
            )

        if primary_win.is_minimized and self.config.agent.skip_when_minimized:
            self._pending_decision_key = candidate_key
            log_event(
                self.logger,
                logging.DEBUG,
                "SKIP_MINIMIZED",
                f"Primary window hwnd=0x{primary_win.hwnd:X} is minimized; deferring transition to {slot_name}",
                rule=rule_name,
                slot=slot_name,
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="skipped_minimized",
                reloaded=reloaded,
                detail="SKIP_MINIMIZED: primary window is minimized",
            )

        slot_cfg = self.config.slots[slot_name]
        if primary_win.is_maximized and not slot_cfg.restore_if_maximized:
            self._pending_decision_key = candidate_key
            log_event(
                self.logger,
                logging.INFO,
                "SKIP_MAXIMIZED",
                f"Primary window hwnd=0x{primary_win.hwnd:X} is maximized and slot {slot_name!r} has restore_if_maximized=false",
                rule=rule_name,
                slot=slot_name,
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="skipped_maximized",
                reloaded=reloaded,
                detail="SKIP_MAXIMIZED: primary window is maximized and restore_if_maximized=false",
            )

        # 6. Cooldown check
        if (
            not bypass_cooldown
            and self._last_move_at is not None
            and self.config.agent.cooldown_ms > 0
            and (now - self._last_move_at) * 1000.0 < (self.config.agent.cooldown_ms - 1e-6)
        ):
            self._pending_decision_key = candidate_key
            remaining_ms = int(self.config.agent.cooldown_ms - (now - self._last_move_at) * 1000.0)
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="cooldown",
                reloaded=reloaded,
                detail=f"COOLDOWN: {max(0, remaining_ms)}ms remaining",
            )

        # 7. Build MovePlans
        try:
            monitors = self.backend.list_monitors()
            primary_plan = build_move_plan(
                config=self.config,
                target_name="primary",
                window=primary_win,
                monitors=monitors,
                slot_name=slot_name,
                rule_name=rule_name,
                reason=reason,
                source_resolution=source_resolution,
                aspect_mode_override=aspect_mode_override,
                align_override=align_override,
                topmost_override=topmost_override,
                is_companion=False,
            )
        except LayoutError as exc:
            log_event(
                self.logger,
                logging.ERROR,
                "LAYOUT_ERROR",
                f"Unable to compute layout for rule {rule_name!r} / slot {slot_name!r}: {exc}",
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="move_failed",
                reloaded=reloaded,
                detail=str(exc),
            )

        plans: list[MovePlan] = [primary_plan]
        plan_windows: dict[int, WindowInfo] = {primary_win.hwnd: primary_win}

        for comp in companions:
            if comp.window_name in ambiguous_windows:
                log_event(
                    self.logger,
                    logging.WARNING,
                    "AMBIGUOUS_TARGET",
                    f"Companion window {comp.window_name!r} matched multiple HWNDs; skipping companion slot {comp.slot!r}",
                    window=comp.window_name,
                    matches=[f"0x{w.hwnd:X}" for w in ambiguous_windows[comp.window_name]],
                )
                continue
            cwin = discovered_windows.get(comp.window_name)
            win_cfg = self.config.windows[comp.window_name]
            is_required = comp.required if comp.required is not None else win_cfg.required
            if cwin is None:
                lvl = logging.WARNING if is_required else logging.DEBUG
                log_event(
                    self.logger,
                    lvl,
                    "COMPANION_MISSING",
                    f"Companion window {comp.window_name!r} not found; skipping companion slot {comp.slot!r}",
                    window=comp.window_name,
                    slot=comp.slot,
                )
                continue
            cslot = self.config.slots[comp.slot]
            if (
                cwin.is_hung
                or cwin.is_cloaked
                or (cwin.is_minimized and self.config.agent.skip_when_minimized)
                or (cwin.is_maximized and not cslot.restore_if_maximized)
            ):
                log_event(
                    self.logger,
                    logging.DEBUG,
                    "COMPANION_SKIPPED",
                    f"Companion window {comp.window_name!r} hung/cloaked/minimized/maximized; skipping",
                    window=comp.window_name,
                )
                continue
            try:
                cplan = build_companion_move_plan(
                    config=self.config,
                    placement=comp,
                    window=cwin,
                    monitors=monitors,
                    rule_name=rule_name,
                    reason=f"companion for {reason}",
                )
            except LayoutError as exc:
                log_event(
                    self.logger,
                    logging.WARNING,
                    "COMPANION_LAYOUT_ERROR",
                    f"Failed to compute layout for companion {comp.window_name!r}: {exc}",
                )
                continue
            plans.append(cplan)
            plan_windows[cwin.hwnd] = cwin

        actionable = [p for p in plans if not p.is_noop]
        if not actionable:
            self._committed_decision_key = candidate_key
            self._pending_decision_key = None
            log_event(
                self.logger,
                logging.DEBUG,
                "NOOP_WITHIN_EPSILON",
                f"Rule {rule_name!r} -> slot {slot_name!r} already within ±{self.config.agent.position_tolerance_px}px",
                rule=rule_name,
                slot=slot_name,
            )
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="noop",
                plans=tuple(plans),
                reloaded=reloaded,
                detail="NOOP_WITHIN_EPSILON: already within position tolerance",
            )

        if self.dry_run:
            for plan in actionable:
                self.planned_moves.append(plan)
                log_event(
                    self.logger,
                    logging.INFO,
                    "DRY_RUN_WOULD_MOVE",
                    (
                        f"[DRY-RUN] Would move {plan.target_name} (hwnd=0x{plan.hwnd:X}) "
                        f"for rule={plan.rule_name} -> slot={plan.slot_name} "
                        f"on {plan.monitor_id}: {plan.current_rect.format_short()} -> "
                        f"{plan.desired_rect.format_short()} (apply={plan.apply_rect.format_short()})"
                    ),
                    target=plan.target_name,
                    rule=plan.rule_name,
                    slot=plan.slot_name,
                    monitor=plan.monitor_id,
                    desired=plan.desired_rect.format_short(),
                )
            self._committed_decision_key = candidate_key
            self._pending_decision_key = None
            self._last_move_at = now
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="dry_run_plan",
                plans=tuple(plans),
                applied_count=0,
                reloaded=reloaded,
                detail=f"DRY_RUN_WOULD_MOVE: planned {len(actionable)} window move(s)",
            )

        applied_count = 0
        primary_failed = False
        access_denied_hit = False
        for plan in actionable:
            win = plan_windows[plan.hwnd]
            self._capture_snapshot_if_needed(plan.target_name, win, now)
            res = self.backend.move_window(plan)
            if res.ok and res.mutated:
                applied_count += 1
                self.planned_moves.append(plan)
                self.applied_moves.append(plan)
                self._last_applied_rect[plan.hwnd] = plan.apply_rect
                self._override_logged_hwnds.discard(plan.hwnd)
                expected_client = win.client_margins.shrink(plan.apply_rect)
                self.probe.notify_agent_move(plan.target_name, expected_client, source_resolution, now)
                log_event(
                    self.logger,
                    logging.INFO,
                    "MOVED",
                    (
                        f"Moved {plan.target_name} (hwnd=0x{plan.hwnd:X}) "
                        f"rule={plan.rule_name} -> slot={plan.slot_name} ({plan.monitor_id}): "
                        f"{plan.current_rect.format_short()} -> {plan.desired_rect.format_short()}"
                    ),
                    target=plan.target_name,
                    rule=plan.rule_name,
                    slot=plan.slot_name,
                    monitor=plan.monitor_id,
                    desired=plan.desired_rect.format_short(),
                )
            elif not res.ok:
                if res.is_access_denied:
                    access_denied_hit = True
                    log_event(
                        self.logger,
                        logging.ERROR,
                        "UIPI_ACCESS_DENIED",
                        res.detail,
                        target=plan.target_name,
                        hwnd=f"0x{plan.hwnd:X}",
                        win32_error=res.error_code,
                    )
                else:
                    log_event(
                        self.logger,
                        logging.WARNING,
                        "MOVE_FAILED",
                        f"Failed to move {plan.target_name} (hwnd=0x{plan.hwnd:X}): {res.detail}",
                        target=plan.target_name,
                        hwnd=f"0x{plan.hwnd:X}",
                    )
                if plan.target_name == "primary":
                    primary_failed = True

        if primary_failed:
            if access_denied_hit:
                base_b = self.config.agent.missing_window_backoff_ms / 1000.0
                max_b = self.config.agent.missing_window_max_backoff_ms / 1000.0
                self._access_denied_backoff_s = (
                    base_b if self._access_denied_backoff_s <= 0 else min(self._access_denied_backoff_s * 2.0, max_b)
                )
                self._access_denied_until = now + self._access_denied_backoff_s
                self._pending_decision_key = candidate_key
            return TickResult(
                tick=tick,
                timestamp=now,
                reading=reading,
                matched_rule=rule_name,
                action="move_failed",
                plans=tuple(plans),
                applied_count=applied_count,
                reloaded=reloaded,
                detail="UIPI_ACCESS_DENIED" if access_denied_hit else "primary window move failed",
            )

        self._access_denied_backoff_s = 0.0
        self._access_denied_until = 0.0
        self._committed_decision_key = candidate_key
        self._pending_decision_key = None
        if applied_count > 0:
            self._last_move_at = now

        return TickResult(
            tick=tick,
            timestamp=now,
            reading=reading,
            matched_rule=rule_name,
            action="applied" if applied_count > 0 else "noop",
            plans=tuple(plans),
            applied_count=applied_count,
            reloaded=reloaded,
            detail=f"MOVED: applied {applied_count} window move(s)",
        )

    def step(self, *, now: float | None = None, bypass_debounce: bool = False) -> TickResult:
        """Execute a single deterministic poll/evaluate/act cycle."""
        cur_now = self.clock() if now is None else now
        self._tick_count += 1
        tick = self._tick_count

        reloaded = self.maybe_reload_config(cur_now)

        # Backoff short-circuit when primary window was missing
        if not bypass_debounce and self._missing_since is not None and cur_now < self._next_discovery_at:
            reading = ProbeReading("unavailable", None, self.probe.source_name, "missing primary window (backoff)", cur_now)
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=None,
                action="missing_window",
                reloaded=reloaded,
                detail="waiting for missing-window backoff",
            )
            self.history.append(result)
            return result

        discovered, ambiguous = self._discover_windows()
        self._update_drag_tracking(discovered, cur_now)

        # Fail-closed ambiguity check on primary window
        if "primary" in ambiguous:
            matches = ambiguous["primary"]
            hwnd_tuple = tuple(w.hwnd for w in matches)
            if hwnd_tuple != self._last_ambiguous_hwnds:
                self._last_ambiguous_hwnds = hwnd_tuple
                log_event(
                    self.logger,
                    logging.WARNING,
                    "AMBIGUOUS_TARGET",
                    (
                        f"Primary window selector matched {len(matches)} windows under on_multiple='fail_closed'; "
                        "refusing to move ambiguous target"
                    ),
                    matches=[f"0x{w.hwnd:X}:{w.title!r}" for w in matches],
                )
            self._reset_debounce()
            reading = ProbeReading("unavailable", None, self.probe.source_name, "ambiguous primary window target", cur_now)
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=None,
                action="ambiguous_target",
                reloaded=reloaded,
                detail=f"AMBIGUOUS_TARGET: {len(matches)} matching windows",
            )
            self.history.append(result)
            return result
        self._last_ambiguous_hwnds = ()

        primary_win = discovered.get("primary")

        if primary_win is None:
            if self._missing_since is None:
                self._missing_since = cur_now
                self._current_backoff_s = self.config.agent.missing_window_backoff_ms / 1000.0
                self._last_missing_log_at = cur_now
                log_event(
                    self.logger,
                    logging.WARNING,
                    "PRIMARY_WINDOW_MISSING",
                    "Primary capture window not found; entering discovery backoff",
                    backoff_ms=int(self._current_backoff_s * 1000),
                )
            else:
                max_b = self.config.agent.missing_window_max_backoff_ms / 1000.0
                self._current_backoff_s = min(self._current_backoff_s * 2.0, max_b)
                if (cur_now - self._last_missing_log_at) >= max_b:
                    self._last_missing_log_at = cur_now
                    log_event(
                        self.logger,
                        logging.INFO,
                        "PRIMARY_WINDOW_STILL_MISSING",
                        "Primary capture window still missing; continuing backoff",
                        backoff_ms=int(self._current_backoff_s * 1000),
                    )
            self._next_discovery_at = cur_now + self._current_backoff_s
            self._last_primary_hwnd = None
            self._committed_decision_key = None
            self._pending_decision_key = None
            self._reset_debounce()

            reading = ProbeReading("unavailable", None, self.probe.source_name, "primary window missing", cur_now)
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=None,
                action="missing_window",
                reloaded=reloaded,
                detail="primary window not found",
            )
            self.history.append(result)
            return result

        # Window present: detect recovery or handle replacement
        if self._missing_since is not None:
            log_event(
                self.logger,
                logging.INFO,
                "PRIMARY_WINDOW_RECOVERED",
                f"Primary capture window recovered: hwnd=0x{primary_win.hwnd:X} title={primary_win.title!r}",
                hwnd=f"0x{primary_win.hwnd:X}",
            )
            self._missing_since = None
            self._current_backoff_s = 0.0
            self._next_discovery_at = 0.0

        if self._last_primary_hwnd != primary_win.hwnd:
            if self._last_primary_hwnd is not None:
                log_event(
                    self.logger,
                    logging.INFO,
                    "PRIMARY_WINDOW_CHANGED",
                    f"Primary window handle changed 0x{self._last_primary_hwnd:X} -> 0x{primary_win.hwnd:X}",
                    hwnd=f"0x{primary_win.hwnd:X}",
                )
            self._last_primary_hwnd = primary_win.hwnd
            self._committed_decision_key = None
            self._pending_decision_key = None
            self._access_denied_until = 0.0
            self._access_denied_backoff_s = 0.0

        # Poll resolution probe
        ctx = ProbeContext(now=cur_now, wall_time=self.wall_clock(), windows=discovered)
        try:
            reading = self.probe.poll(ctx)
        except Exception as exc:  # pragma: no cover - defensive guard
            reading = ProbeReading("error", None, self.probe.source_name, f"unhandled probe exception: {exc}", cur_now)
            log_event(self.logger, logging.ERROR, "PROBE_EXCEPTION", f"Probe raised exception: {exc}")

        if reading.status in ("unavailable", "error"):
            self._reset_debounce()
            lvl = logging.WARNING if reading.status == "error" else logging.DEBUG
            log_event(
                self.logger,
                lvl,
                f"PROBE_{reading.status.upper()}",
                f"Probe {reading.source} returned {reading.status}: {reading.detail}",
                source=reading.source,
            )
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=None,
                action="probe_unavailable",
                reloaded=reloaded,
                detail=reading.detail,
            )
            self.history.append(result)
            return result

        if reading.status == "no_signal":
            sl = self.config.signal_lost
            cand_key: tuple[Any, ...] = ("no_signal", sl.action, sl.slot)
            stable = self._update_debounce(
                cand_key,
                cur_now,
                min_samples=sl.debounce_samples,
                min_ms=sl.debounce_ms,
                bypass=bypass_debounce,
            )
            if not stable:
                result = TickResult(
                    tick=tick,
                    timestamp=cur_now,
                    reading=reading,
                    matched_rule="__signal_lost__",
                    action="debouncing",
                    reloaded=reloaded,
                    detail=f"DEBOUNCING: no_signal ({self._candidate_count}/{sl.debounce_samples})",
                )
                self.history.append(result)
                return result

            if sl.action == "hold":
                if self._committed_decision_key != cand_key:
                    log_event(
                        self.logger,
                        logging.INFO,
                        "NO_SIGNAL_HOLD",
                        f"Signal lost ({reading.detail}); holding current window placement",
                    )
                    self._committed_decision_key = cand_key
                    self._pending_decision_key = None
                result = TickResult(
                    tick=tick,
                    timestamp=cur_now,
                    reading=reading,
                    matched_rule="__signal_lost__",
                    action="signal_lost_hold",
                    reloaded=reloaded,
                    detail="NO_SIGNAL_HOLD: holding placement",
                )
                self.history.append(result)
                return result

            assert sl.slot is not None
            result = self._execute_slot_transition(
                tick=tick,
                now=cur_now,
                reading=reading,
                candidate_key=cand_key,
                rule_name="__signal_lost__",
                slot_name=sl.slot,
                reason=f"signal lost ({reading.detail})",
                primary_win=primary_win,
                discovered_windows=discovered,
                ambiguous_windows=ambiguous,
                source_resolution=None,
                companions=sl.companions,
                bypass_cooldown=bypass_debounce,
                reloaded=reloaded,
            )
            self.history.append(result)
            return result

        # reading.status == "ok"
        assert reading.resolution is not None
        res = reading.resolution
        rule = match_rule(res, self.config.rules)
        if rule is None:
            cand_key = ("no_rule", res.width, res.height)
            self._update_debounce(
                cand_key,
                cur_now,
                min_samples=self.config.agent.debounce_samples,
                min_ms=self.config.agent.debounce_ms,
                bypass=bypass_debounce,
            )
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=None,
                action="no_matching_rule",
                reloaded=reloaded,
                detail=f"NO_MATCHING_RULE: {res.label}",
            )
            self.history.append(result)
            return result

        cand_key = ("rule", rule.name, rule.slot, res.width, res.height)
        stable = self._update_debounce(
            cand_key,
            cur_now,
            min_samples=self.config.agent.debounce_samples,
            min_ms=self.config.agent.debounce_ms,
            bypass=bypass_debounce,
        )
        if not stable:
            result = TickResult(
                tick=tick,
                timestamp=cur_now,
                reading=reading,
                matched_rule=rule.name,
                action="debouncing",
                reloaded=reloaded,
                detail=(
                    f"DEBOUNCING: {res.label} -> {rule.name} "
                    f"({self._candidate_count}/{self.config.agent.debounce_samples})"
                ),
            )
            self.history.append(result)
            return result

        result = self._execute_slot_transition(
            tick=tick,
            now=cur_now,
            reading=reading,
            candidate_key=cand_key,
            rule_name=rule.name,
            slot_name=rule.slot,
            reason=f"resolution {res.label} matched rule {rule.name}",
            primary_win=primary_win,
            discovered_windows=discovered,
            ambiguous_windows=ambiguous,
            source_resolution=res,
            aspect_mode_override=rule.aspect_mode,
            align_override=rule.align,
            topmost_override=rule.topmost,
            companions=rule.companions,
            bypass_cooldown=bypass_debounce,
            reloaded=reloaded,
        )
        self.history.append(result)
        return result

    def _sleep_interruptible(self, seconds: float) -> None:
        end = self.clock() + max(0.0, seconds)
        while not self.should_stop():
            remaining = end - self.clock()
            if remaining <= 0:
                break
            self.sleeper(min(remaining, 0.25))

    def run(
        self,
        *,
        once: bool = False,
        max_ticks: int | None = None,
        step_clock_ms: int | None = None,
        stop_on_probe_exhausted: bool = False,
    ) -> list[TickResult]:
        """Run the controller loop until --once finishes, max_ticks reached, or stop requested."""
        results: list[TickResult] = []
        wrote_pid = False
        if not once and not self.dry_run:
            self.write_pid_file()
            wrote_pid = True

        virtual_now: float | None = 0.0 if step_clock_ms is not None else None
        try:
            while not self.should_stop():
                if stop_on_probe_exhausted and self.probe.is_exhausted():
                    break
                if max_ticks is not None and len(results) >= max_ticks:
                    break

                res = self.step(now=virtual_now, bypass_debounce=once)
                results.append(res)

                if once:
                    break
                if stop_on_probe_exhausted and self.probe.is_exhausted():
                    break
                if max_ticks is not None and len(results) >= max_ticks:
                    break

                if step_clock_ms is not None:
                    assert virtual_now is not None
                    virtual_now += step_clock_ms / 1000.0
                else:
                    self._sleep_interruptible(self.config.agent.poll_interval_ms / 1000.0)
        finally:
            if self.restore_on_exit:
                self.restore_snapshots()
            if wrote_pid:
                self.cleanup_pid_files()

        return results
