"""Command-line interface for the Samsung Ark Gen 2 capture-card microagent."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
import signal
import sys
from typing import Any

from . import __version__
from .config import AppConfig, CaptureDeviceConfig, ConfigError, SimulationConfig, load_config
from .controller import CaptureAgentController
from .device_discovery import (
    CaptureDeviceCheckResult,
    enumerate_windows_capture_devices,
    evaluate_capture_devices,
)
from .lifecycle import (
    AgentAlreadyRunningError,
    LiveProcessInspector,
    stop_agent_by_pid_file,
)
from .logging_utils import close_logger_handlers, configure_logging
from .models import FrameMargins, MonitorInfo, Rect, WindowInfo
from .probes import build_probe
from .window_backend import (
    DryRunGuardBackend,
    SimulatedWindowBackend,
    Win32WindowBackend,
    WindowBackend,
    WindowBackendError,
)

_SENTINEL_FROM_CONFIG = "__FROM_CONFIG__"


def _default_simulation_for_config(config: AppConfig) -> SimulationConfig:
    """Synthesize a 3840x2160 Ark monitor + matching virtual windows when config has no simulation section."""
    ark_bounds = Rect(0, 0, 3840, 2160)
    ark_work = Rect(0, 0, 3840, 2112)
    monitors = (
        MonitorInfo(
            id=r"\\.\DISPLAY1",
            index=0,
            primary=True,
            bounds=ark_bounds,
            work_area=ark_work,
            dpi=96,
            friendly_name="Simulated Samsung Odyssey Ark 3840x2160",
        ),
    )
    windows: list[WindowInfo] = []
    for idx, (name, sel) in enumerate(config.windows.items()):
        title = sel.title_contains or (f"Ark Capture Preview ({name})" if name == "primary" else f"Host Workspace ({name})")
        proc = sel.process_name or ("capture_app.exe" if name == "primary" else f"{name}.exe")
        cls = sel.class_name or "SimulatedWindowClass"
        rect = Rect(100 + idx * 80, 100 + idx * 60, 1920, 1080)
        margins = FrameMargins(left=7, top=0, right=7, bottom=7)
        client_margins = FrameMargins(left=8, top=31, right=8, bottom=8)
        windows.append(
            WindowInfo(
                hwnd=0x10000 + idx,
                title=title,
                class_name=cls,
                process_name=proc,
                pid=9000 + idx,
                rect=rect,
                visible_rect=margins.shrink(rect),
                client_rect=client_margins.shrink(rect),
                frame_margins=margins,
                client_margins=client_margins,
                normal_rect=rect,
                process_create_time=100000 + idx,
                dpi=96,
            )
        )
    return SimulationConfig(monitors=monitors, windows=tuple(windows))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ark-capture-agent",
        description=(
            "Capture-card resolution monitor and window-layout microagent for Samsung Ark Gen 2 "
            "stacked / multi-region views."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="Path to JSON configuration file.",
    )
    parser.add_argument(
        "--validate-config",
        nargs="?",
        const=_SENTINEL_FROM_CONFIG,
        default=None,
        metavar="PATH",
        help="Strictly validate a JSON configuration file (uses --config if PATH omitted) and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and log planned moves through a strict dry-run barrier without modifying any window.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll/evaluation cycle (bypassing debounce) and exit.",
    )
    parser.add_argument(
        "--simulate",
        nargs="?",
        const=_SENTINEL_FROM_CONFIG,
        default=None,
        metavar="SCENARIO_PATH",
        help=(
            "Run deterministically against SimulatedWindowBackend (never touches real windows). "
            "Optionally pass a scenario config path supplying simulated monitors/windows/replay events."
        ),
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="Request graceful shutdown of a running agent matching --config's PID file (verifies PID + identity).",
    )
    parser.add_argument(
        "--stop-timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="Seconds to wait for graceful exit/restore during --stop (default: 10).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --stop, escalate to identity-verified termination only if graceful stop times out.",
    )
    parser.add_argument(
        "--list-monitors",
        action="store_true",
        help="Enumerate attached monitors (or simulated monitors with --simulate) and exit.",
    )
    parser.add_argument(
        "--list-windows",
        action="store_true",
        help="Enumerate windows (or simulated windows with --simulate) and exit.",
    )
    parser.add_argument(
        "--list-capture-devices",
        action="store_true",
        help=(
            "Read-only metadata check for video capture devices (e.g., Elgato 4K Pro) using "
            "configured include/exclude patterns without opening or claiming any capture pin."
        ),
    )
    parser.add_argument(
        "--all-windows",
        action="store_true",
        help="Include invisible windows when used with --list-windows.",
    )
    parser.add_argument(
        "--filter",
        metavar="REGEX",
        help="Optional case-insensitive regex filter on title/process/class for --list-windows.",
    )
    parser.add_argument(
        "--restore-on-exit",
        action="store_true",
        help="Restore windows moved by the agent to their pre-agent baselines on clean exit.",
    )
    parser.add_argument(
        "--no-hot-reload",
        action="store_true",
        help="Disable periodic config file hot-reload checking for this run.",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Override logging verbosity level.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            "Output machine-readable JSON for --validate-config, --list-monitors, --list-windows, "
            "--list-capture-devices, --stop, or --simulate."
        ),
    )
    return parser

def _format_monitors(monitors: list[MonitorInfo], as_json: bool) -> str:
    if as_json:
        payload = [
            {
                "index": m.index,
                "id": m.id,
                "primary": m.primary,
                "friendly_name": m.friendly_name,
                "dpi": m.dpi,
                "bounds": m.bounds.to_dict(),
                "work_area": m.work_area.to_dict(),
            }
            for m in monitors
        ]
        return json.dumps(payload, indent=2)

    lines = [f"Monitors ({len(monitors)}):"]
    for m in monitors:
        flags = " [PRIMARY]" if m.primary else ""
        dpi = f" dpi={m.dpi}" if m.dpi is not None else ""
        fname = f" ({m.friendly_name})" if m.friendly_name else ""
        lines.append(
            f"  [{m.index}] {m.id}{fname}{flags}{dpi}\n"
            f"      bounds:    {m.bounds.format_short()}\n"
            f"      work_area: {m.work_area.format_short()}"
        )
    return "\n".join(lines)


def _format_windows(windows: list[WindowInfo], as_json: bool) -> str:
    if as_json:
        payload = [
            {
                "hwnd": w.hwnd,
                "hwnd_hex": f"0x{w.hwnd:X}",
                "pid": w.pid,
                "process_name": w.process_name,
                "class_name": w.class_name,
                "title": w.title,
                "rect": w.rect.to_dict(),
                "visible_rect": w.visible_rect.to_dict() if w.visible_rect else None,
                "client_rect": w.client_rect.to_dict() if w.client_rect else None,
                "is_visible": w.is_visible,
                "is_minimized": w.is_minimized,
                "is_maximized": w.is_maximized,
                "is_cloaked": w.is_cloaked,
                "is_tool_window": w.is_tool_window,
                "is_owned": w.is_owned,
                "topmost": w.topmost,
                "is_hung": w.is_hung,
                "dpi": w.dpi,
            }
            for w in windows
        ]
        return json.dumps(payload, indent=2)

    lines = [f"Windows ({len(windows)}):"]
    for w in windows:
        tags: list[str] = []
        if not w.is_visible:
            tags.append("hidden")
        if w.is_cloaked:
            tags.append("cloaked")
        if w.is_tool_window:
            tags.append("tool")
        if w.is_owned:
            tags.append("owned")
        if w.is_minimized:
            tags.append("minimized")
        if w.is_maximized:
            tags.append("maximized")
        if w.topmost:
            tags.append("topmost")
        if w.is_hung:
            tags.append("HUNG")
        tag_str = f" [{' '.join(tags)}]" if tags else ""
        client_str = w.client_rect.format_short() if w.client_rect else "n/a"
        lines.append(
            f"  hwnd=0x{w.hwnd:X} pid={w.pid} proc={w.process_name or '?'} class={w.class_name or '?'}{tag_str}\n"
            f"      title:  {w.title!r}\n"
            f"      outer:  {w.rect.format_short()}  client: {client_str}"
        )
    return "\n".join(lines)


def _format_capture_devices(result: CaptureDeviceCheckResult, as_json: bool) -> str:
    if as_json:
        payload = {
            "platform_supported": result.platform_supported,
            "target_present": result.target_present,
            "matched_count": len(result.matched_devices),
            "ignored_count": len(result.ignored_devices),
            "devices": [
                {
                    "friendly_name": d.friendly_name,
                    "source": d.source,
                    "device_path": d.device_path,
                    "present": d.present,
                    "matched": d.matched,
                    "ignored": d.ignored,
                    "ignore_reason": d.ignore_reason,
                }
                for d in result.all_devices
            ],
        }
        return json.dumps(payload, indent=2)

    if not result.platform_supported:
        return (
            "Capture devices (read-only metadata check): Windows registry enumeration is unavailable "
            f"on platform {sys.platform!r} (use --simulate SCENARIO to test simulated devices)."
        )
    lines = [
        f"Capture devices ({len(result.all_devices)} enumerated, read-only; capture pins not opened):",
        f"  target_present: {result.target_present} (matched={len(result.matched_devices)}, ignored={len(result.ignored_devices)})",
    ]
    for d in result.all_devices:
        tag = "MATCHED" if d.matched else ("IGNORED" if d.ignored else "other")
        extra = f" ({d.ignore_reason})" if d.ignore_reason else ""
        lines.append(f"  [{tag}] {d.friendly_name!r} source={d.source} present={d.present}{extra}")
    return "\n".join(lines)


def _run_list_capture_devices(args: argparse.Namespace) -> int:
    cfg: AppConfig | None = None
    if args.config:
        try:
            cfg = load_config(args.config)
        except ConfigError as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            return 2

    dev_cfg = cfg.capture_device if cfg is not None else CaptureDeviceConfig()
    if args.simulate is not None:
        try:
            _, sim_spec, scenario_cfg = _resolve_simulation_backend(cfg, args.simulate, dry_run=True)
        except ConfigError as exc:
            print(f"Simulation scenario error: {exc}", file=sys.stderr)
            return 2
        if cfg is None and scenario_cfg is not None:
            dev_cfg = scenario_cfg.capture_device
        raw_devs = list(sim_spec.capture_devices)
        platform_supported = True
    else:
        platform_supported = sys.platform == "win32"
        raw_devs = enumerate_windows_capture_devices() if platform_supported else []

    result = evaluate_capture_devices(
        raw_devs,
        dev_cfg.friendly_name_patterns,
        dev_cfg.exclude_name_patterns,
        platform_supported=platform_supported,
    )
    print(_format_capture_devices(result, as_json=args.json))
    return 0


def _resolve_simulation_backend(
    config: AppConfig | None,
    simulate_arg: str,
    *,
    dry_run: bool,
) -> tuple[SimulatedWindowBackend, SimulationConfig, AppConfig | None]:
    scenario_cfg: AppConfig | None = None
    if simulate_arg != _SENTINEL_FROM_CONFIG:
        scenario_cfg = load_config(simulate_arg)

    sim_spec: SimulationConfig | None = None
    if scenario_cfg is not None and scenario_cfg.simulation is not None:
        sim_spec = scenario_cfg.simulation
    elif config is not None and config.simulation is not None:
        sim_spec = config.simulation
    elif config is not None:
        sim_spec = _default_simulation_for_config(config)
    elif scenario_cfg is not None:
        sim_spec = _default_simulation_for_config(scenario_cfg)
    else:
        ark_bounds = Rect(0, 0, 3840, 2160)
        ark_work = Rect(0, 0, 3840, 2112)
        sim_spec = SimulationConfig(
            monitors=(
                MonitorInfo(
                    id=r"\\.\DISPLAY1",
                    index=0,
                    primary=True,
                    bounds=ark_bounds,
                    work_area=ark_work,
                    dpi=96,
                    friendly_name="Simulated Samsung Odyssey Ark 3840x2160",
                ),
            ),
            windows=(),
        )

    backend = SimulatedWindowBackend(sim_spec.monitors, sim_spec.windows, dry_run=dry_run)
    return backend, sim_spec, scenario_cfg


def _run_validate_config(target_path: str, as_json: bool) -> int:
    try:
        cfg = load_config(target_path)
    except ConfigError as exc:
        if as_json:
            print(json.dumps({"valid": False, "path": target_path, "error": str(exc)}, indent=2))
        else:
            print(f"INVALID CONFIG ({target_path}): {exc}", file=sys.stderr)
        return 2

    summary = {
        "valid": True,
        "path": str(cfg.config_path),
        "schema_version": cfg.schema_version,
        "probe_type": cfg.probe.type,
        "monitors": sorted(cfg.monitors.keys()),
        "windows": sorted(cfg.windows.keys()),
        "slots": sorted(cfg.slots.keys()),
        "rules": [r.name for r in cfg.rules],
        "has_fallback_rule": any(r.enabled and r.fallback for r in cfg.rules),
        "signal_lost_action": cfg.signal_lost.action,
        "has_simulation": cfg.simulation is not None,
    }
    if as_json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"VALID CONFIG: {cfg.config_path}\n"
            f"  probe:       {cfg.probe.type}\n"
            f"  monitors:    {', '.join(summary['monitors'])}\n"
            f"  windows:     {', '.join(summary['windows'])}\n"
            f"  slots:       {', '.join(summary['slots'])}\n"
            f"  rules:       {len(cfg.rules)} ({', '.join(summary['rules'])})\n"
            f"  signal_lost: {cfg.signal_lost.action}"
            + (f" -> {cfg.signal_lost.slot}" if cfg.signal_lost.slot else "")
        )
    return 0


def _run_stop_command(args: argparse.Namespace) -> int:
    if not args.config:
        print("Error: --stop requires --config PATH", file=sys.stderr)
        return 2
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    if cfg.agent.pid_file is None:
        print("Error: config agent.pid_file is null; cannot locate running agent", file=sys.stderr)
        return 2

    inspector = LiveProcessInspector()
    res = stop_agent_by_pid_file(
        cfg.agent.pid_file,
        cfg.agent.stop_file,
        inspector,
        timeout_s=args.stop_timeout,
        force=args.force,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": res.ok,
                    "status": res.status,
                    "killed": res.killed,
                    "detail": res.detail,
                    "pid_file": str(cfg.agent.pid_file),
                },
                indent=2,
            )
        )
    else:
        stream = sys.stdout if res.ok else sys.stderr
        print(f"{res.status}: {res.detail}", file=stream)
    return 0 if res.ok else 1


def _run_discovery_command(args: argparse.Namespace) -> int:
    backend: WindowBackend
    if args.simulate is not None:
        cfg: AppConfig | None = None
        if args.config:
            try:
                cfg = load_config(args.config)
            except ConfigError as exc:
                print(f"Config error: {exc}", file=sys.stderr)
                return 2
        try:
            sim_b, _, _ = _resolve_simulation_backend(cfg, args.simulate, dry_run=True)
            backend = DryRunGuardBackend(sim_b)
        except ConfigError as exc:
            print(f"Simulation scenario error: {exc}", file=sys.stderr)
            return 2
    else:
        try:
            backend = DryRunGuardBackend(Win32WindowBackend(dry_run=True))
        except WindowBackendError as exc:
            print(f"Backend error: {exc}", file=sys.stderr)
            return 2

    if args.list_monitors:
        try:
            monitors = backend.list_monitors()
        except WindowBackendError as exc:
            print(f"Failed to list monitors: {exc}", file=sys.stderr)
            return 1
        print(_format_monitors(monitors, as_json=args.json))
        return 0

    if args.list_windows:
        filter_re: re.Pattern[str] | None = None
        if args.filter:
            try:
                filter_re = re.compile(args.filter, re.IGNORECASE)
            except re.error as exc:
                print(f"Invalid --filter regex {args.filter!r}: {exc}", file=sys.stderr)
                return 2
        try:
            windows = backend.list_windows(include_invisible=args.all_windows)
        except WindowBackendError as exc:
            print(f"Failed to list windows: {exc}", file=sys.stderr)
            return 1
        if filter_re is not None:
            windows = [
                w
                for w in windows
                if filter_re.search(w.title) or filter_re.search(w.process_name) or filter_re.search(w.class_name)
            ]
        print(_format_windows(windows, as_json=args.json))
        return 0

    return 0


def _print_simulation_report(
    *,
    config: AppConfig,
    backend: SimulatedWindowBackend,
    controller: CaptureAgentController,
    results: list[Any],
    as_json: bool,
) -> None:
    transitions: list[dict[str, Any]] = []
    for tr in results:
        if tr.action in ("applied", "dry_run_plan", "signal_lost_hold"):
            transitions.append(
                {
                    "tick": tr.tick,
                    "t_sec": round(tr.timestamp, 3),
                    "probe_status": tr.reading.status,
                    "resolution": tr.reading.resolution.label if tr.reading.resolution else None,
                    "rule": tr.matched_rule,
                    "action": tr.action,
                    "detail": tr.detail,
                    "plans": [
                        {
                            "target": p.target_name,
                            "hwnd": p.hwnd,
                            "slot": p.slot_name,
                            "monitor": p.monitor_id,
                            "current": p.current_rect.to_dict(),
                            "desired": p.desired_rect.to_dict(),
                            "apply": p.apply_rect.to_dict(),
                            "is_noop": p.is_noop,
                        }
                        for p in tr.plans
                    ],
                }
            )

    summary = {
        "config": str(config.config_path) if config.config_path else "<memory>",
        "mode": "dry-run" if controller.dry_run else "simulated-apply",
        "ticks": len(results),
        "planned_moves": len(controller.planned_moves),
        "applied_moves": len(controller.applied_moves),
        "backend_mutations": backend.mutation_count,
        "transitions": transitions,
        "final_windows": [
            {
                "hwnd": w.hwnd,
                "title": w.title,
                "rect": w.rect.to_dict(),
                "visible_rect": w.visible_rect.to_dict() if w.visible_rect else None,
            }
            for w in backend.list_windows(include_invisible=True)
        ],
    }

    if as_json:
        print(json.dumps(summary, indent=2))
        return

    print(
        f"=== Simulation Report ({summary['mode']}) ===\n"
        f"Config:            {summary['config']}\n"
        f"Ticks executed:    {summary['ticks']}\n"
        f"Planned moves:     {summary['planned_moves']}\n"
        f"Backend mutations: {summary['backend_mutations']}\n"
        f"Transitions ({len(transitions)}):"
    )
    for item in transitions:
        res_str = item["resolution"] or item["probe_status"]
        print(f"  tick {item['tick']:>2} (t={item['t_sec']:5.2f}s) [{res_str}] rule={item['rule']} action={item['action']}")
        for p in item["plans"]:
            if p["is_noop"]:
                continue
            cur = p["current"]
            des = p["desired"]
            print(
                f"      -> {p['target']} slot={p['slot']} ({p['monitor']}): "
                f"{cur['width']}x{cur['height']}@({cur['x']},{cur['y']}) -> "
                f"{des['width']}x{des['height']}@({des['x']},{des['y']})"
            )


def _install_signal_handlers(controller: CaptureAgentController) -> list[tuple[int, Any]]:
    previous: list[tuple[int, Any]] = []

    def _handler(signum: int, _frame: Any) -> None:
        controller.request_stop(f"signal {signum}")

    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            old = signal.signal(sig, _handler)
            previous.append((sig, old))
        except (ValueError, OSError):
            pass
    return previous


def _restore_signal_handlers(previous: list[tuple[int, Any]]) -> None:
    for sig, old in previous:
        try:
            signal.signal(sig, old)
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    # 1. --validate-config
    if args.validate_config is not None:
        target = args.config if args.validate_config == _SENTINEL_FROM_CONFIG else args.validate_config
        if not target:
            print("Error: --validate-config requires a path or --config PATH", file=sys.stderr)
            return 2
        return _run_validate_config(target, as_json=args.json)

    # 2. --stop
    if args.stop:
        return _run_stop_command(args)

    # 3. --list-monitors / --list-windows / --list-capture-devices
    if args.list_capture_devices:
        return _run_list_capture_devices(args)
    if args.list_monitors or args.list_windows:
        return _run_discovery_command(args)

    if not args.config:
        if args.simulate is not None and args.simulate != _SENTINEL_FROM_CONFIG:
            config_path = args.simulate
        else:
            parser.error("--config PATH is required (or pass --validate-config / --list-monitors / --list-windows)")
            return 2
    else:
        config_path = args.config

    try:
        config = load_config(config_path)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.no_hot_reload and config.agent.hot_reload:
        config = replace(config, agent=replace(config.agent, hot_reload=False))

    effective_dry_run = bool(args.dry_run or config.agent.dry_run)
    effective_restore = bool(args.restore_on_exit or config.agent.restore_on_exit)
    is_sim = args.simulate is not None

    root_logger = configure_logging(
        config.logging,
        disable_file=(is_sim or effective_dry_run),
        level_override=args.log_level,
    )

    try:
        if is_sim:
            try:
                sim_backend, sim_spec, scenario_cfg = _resolve_simulation_backend(
                    config, args.simulate, dry_run=effective_dry_run
                )
            except ConfigError as exc:
                print(f"Simulation scenario error: {exc}", file=sys.stderr)
                return 2

            effective_backend: WindowBackend = DryRunGuardBackend(sim_backend) if effective_dry_run else sim_backend
            probe_cfg = config.probe
            if scenario_cfg is not None and scenario_cfg.probe.type == "replay" and config.probe.type != "replay":
                probe_cfg = scenario_cfg.probe
            probe = build_probe(probe_cfg)

            controller = CaptureAgentController(
                config,
                effective_backend,
                probe=probe,
                dry_run=effective_dry_run,
                restore_on_exit=effective_restore,
                manage_pid_file=False,
                reconfigure_logging_on_reload=False,
                device_enumerator=(lambda: list(sim_spec.capture_devices)),
            )
            step_ms = (
                sim_spec.tick_step_ms
                if sim_spec.tick_step_ms is not None
                else config.agent.poll_interval_ms
            )
            max_ticks = 1 if args.once else (sim_spec.max_ticks if sim_spec.max_ticks is not None else 200)
            results = controller.run(
                once=args.once,
                max_ticks=max_ticks,
                step_clock_ms=step_ms,
                stop_on_probe_exhausted=(probe_cfg.type == "replay" and not probe_cfg.loop),
            )
            _print_simulation_report(
                config=config,
                backend=sim_backend,
                controller=controller,
                results=results,
                as_json=args.json,
            )
            return 0

        # Real Windows execution
        try:
            raw_backend = Win32WindowBackend(
                dry_run=effective_dry_run,
                hung_timeout_ms=config.agent.hung_window_timeout_ms,
            )
        except WindowBackendError as exc:
            print(f"Backend error: {exc}", file=sys.stderr)
            return 2

        effective_win_backend: WindowBackend = DryRunGuardBackend(raw_backend) if effective_dry_run else raw_backend
        controller = CaptureAgentController(
            config,
            effective_win_backend,
            dry_run=effective_dry_run,
            restore_on_exit=effective_restore,
            manage_pid_file=(not args.once and not effective_dry_run),
        )
        root_logger.info(
            "Starting ark-capture-agent v%s (config=%s dry_run=%s once=%s restore_on_exit=%s)",
            __version__,
            config.config_path,
            effective_dry_run,
            args.once,
            effective_restore,
        )
        prev_signals = _install_signal_handlers(controller)
        try:
            controller.run(once=args.once)
        except AgentAlreadyRunningError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        finally:
            _restore_signal_handlers(prev_signals)
        return 0
    finally:
        close_logger_handlers(root_logger)


if __name__ == "__main__":
    raise SystemExit(main())
