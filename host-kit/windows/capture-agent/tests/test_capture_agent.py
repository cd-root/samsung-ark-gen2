"""Comprehensive deterministic test suite for the Samsung Ark Gen 2 capture-card microagent.

Covers strict config validation, resolution parsing, all probe adapters, layout math,
monitor selection, scenarios S-01 through S-13 from NeonCaptureAcceptancePlan,
dry-run mutation barriers, UIPI backoff, PID lifecycle, logging, and CLI behavior.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from capture_agent import __version__
from capture_agent.cli import main as cli_main
from capture_agent.config import (
    ConfigError,
    load_config,
    loads_strict_json,
    parse_aspect_value,
    parse_config_dict,
)
from capture_agent.controller import CaptureAgentController
from capture_agent.device_discovery import CaptureDeviceInfo, evaluate_capture_devices
from capture_agent.layout import (
    LayoutError,
    align_rect,
    build_move_plan,
    clamp_rect,
    compute_desired_rect,
    match_rule,
    resolve_slot_rect,
    select_monitor,
    snap_rect,
)
from capture_agent.lifecycle import (
    AgentAlreadyRunningError,
    FakeProcessInspector,
    PidRecord,
    ProcessIdentity,
    acquire_pid_file,
    check_pid_status,
    stop_agent_by_pid_file,
)
from capture_agent.logging_utils import close_logger_handlers, configure_logging, log_event
from capture_agent.models import (
    FrameMargins,
    MonitorInfo,
    ProbeReading,
    Rect,
    Resolution,
    WindowInfo,
)
from capture_agent.probes import (
    ProbeContext,
    ResolutionProbe,
    build_probe,
    parse_resolution_mapping,
    parse_resolution_text,
)
from capture_agent.window_backend import (
    DryRunGuardBackend,
    SimulatedWindowBackend,
    resolve_window_selector,
)


# --- Helpers ---


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now

    def advance_ms(self, ms: float) -> float:
        self.now += ms / 1000.0
        return self.now


class ScriptedProbe(ResolutionProbe):
    """Test helper returning explicit ProbeReadings on demand."""

    def __init__(self, initial: ProbeReading | None = None) -> None:
        super().__init__("scripted")
        self.current = initial or ProbeReading("unavailable", None, "scripted", "init")
        self.move_notifications: list[tuple[str, Rect, Resolution | None, float]] = []

    def set_ok(self, w: int, h: int, refresh_hz: float | None = None, detail: str = "") -> None:
        self.current = ProbeReading("ok", Resolution(w, h, refresh_hz), "scripted", detail)

    def set_status(self, status: str, detail: str = "") -> None:
        self.current = ProbeReading(status, None, "scripted", detail)  # type: ignore[arg-type]

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        return ProbeReading(
            self.current.status,
            self.current.resolution,
            self.current.source,
            self.current.detail,
            ctx.now,
        )

    def notify_agent_move(
        self,
        target_name: str,
        expected_client_rect: Rect,
        applied_resolution: Resolution | None,
        now: float,
    ) -> None:
        self.move_notifications.append((target_name, expected_client_rect, applied_resolution, now))


def ark_monitor(
    *,
    work_h: int = 2112,
    dpi: int = 144,
) -> MonitorInfo:
    return MonitorInfo(
        id=r"\\.\DISPLAY1",
        index=0,
        primary=True,
        bounds=Rect(0, 0, 3840, 2160),
        work_area=Rect(0, 0, 3840, work_h),
        dpi=dpi,
        friendly_name="Samsung Odyssey Ark Gen 2",
    )


def make_window(
    *,
    hwnd: int = 0x1001,
    title: str = "Ark Capture Preview",
    class_name: str = "CaptureWindow",
    process_name: str = "obs64.exe",
    pid: int = 500,
    rect: Rect = Rect(100, 100, 1280, 720),
    frame_margins: FrameMargins = FrameMargins(),
    client_margins: FrameMargins = FrameMargins(),
    is_minimized: bool = False,
    is_maximized: bool = False,
    is_visible: bool = True,
    is_user_dragging: bool = False,
    topmost: bool = False,
    is_hung: bool = False,
    is_cloaked: bool = False,
    is_tool_window: bool = False,
    is_owned: bool = False,
    normal_rect: Rect | None = None,
    process_create_time: int | None = 100000,
) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        title=title,
        class_name=class_name,
        process_name=process_name,
        pid=pid,
        rect=rect,
        visible_rect=frame_margins.shrink(rect),
        client_rect=client_margins.shrink(rect),
        frame_margins=frame_margins,
        client_margins=client_margins,
        is_minimized=is_minimized,
        is_maximized=is_maximized,
        is_visible=is_visible,
        is_user_dragging=is_user_dragging,
        topmost=topmost,
        is_hung=is_hung,
        is_cloaked=is_cloaked,
        is_tool_window=is_tool_window,
        is_owned=is_owned,
        normal_rect=normal_rect if normal_rect is not None else rect,
        process_create_time=process_create_time,
    )


def base_config_dict(**overrides: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "schema_version": 1,
        "agent": {
            "poll_interval_ms": 250,
            "debounce_samples": 2,
            "debounce_ms": 500,
            "cooldown_ms": 0,
            "position_tolerance_px": 2,
            "hot_reload": False,
            "pid_file": None,
            "user_drag_cooldown_ms": 5000,
        },
        "logging": {"level": "WARNING", "file": None, "console": False},
        "monitors": {
            "primary": {"selector": "primary"},
        },
        "windows": {
            "primary": {"title_contains": "Ark Capture", "on_multiple": "fail_closed"},
        },
        "probe": {
            "type": "replay",
            "events": [{"status": "ok", "resolution": "3840x1080"}],
        },
        "slots": {
            "bottom_full": {
                "monitor": "primary",
                "area": "bounds",
                "units": "pixels",
                "x": 0,
                "y": 1080,
                "width": 3840,
                "height": 1080,
                "aspect_mode": "fit",
                "align": "center",
                "frame_compensation": "dwm",
            },
            "bottom_work": {
                "monitor": "primary",
                "area": "work_area",
                "units": "normalized",
                "x": 0.0,
                "y": 0.5,
                "width": 1.0,
                "height": 0.5,
                "aspect_mode": "fit",
                "align": "center",
                "frame_compensation": "dwm",
            },
            "top_full": {
                "monitor": "primary",
                "area": "bounds",
                "units": "pixels",
                "x": 0,
                "y": 0,
                "width": 3840,
                "height": 1080,
                "aspect_mode": "fit",
                "align": "center",
                "frame_compensation": "dwm",
            },
        },
        "rules": [
            {
                "name": "ultrawide_32_9",
                "priority": 200,
                "match": {"aspect": "32:9", "aspect_tolerance": 0.03},
                "slot": "bottom_full",
            },
            {
                "name": "fallback_rule",
                "priority": 0,
                "fallback": True,
                "slot": "bottom_full",
            },
        ],
        "signal_lost": {
            "action": "hold",
            "debounce_samples": 2,
            "debounce_ms": 500,
        },
    }
    cfg.update(overrides)
    return cfg


# =============================================================================
# 1. Config Validation & Strict JSON Tests (RG-13)
# =============================================================================


def test_example_configs_validate_cleanly() -> None:
    stacked = load_config(AGENT_DIR / "config.ark-stacked.example.json")
    demo = load_config(AGENT_DIR / "simulation.ark-demo.example.json")
    assert stacked.schema_version == 1
    assert stacked.probe.type == "chain"
    assert any(r.fallback for r in stacked.rules)
    assert demo.probe.type == "replay"
    assert demo.simulation is not None
    assert len(demo.simulation.monitors) == 2


def test_utf8_bom_config_loads_cleanly(tmp_path: Path) -> None:
    cfg_file = tmp_path / "bom-config.json"
    raw = json.dumps(base_config_dict())
    # PowerShell 5.1 Out-File -Encoding utf8 prepends UTF-8 BOM (EF BB BF)
    cfg_file.write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))
    cfg = load_config(cfg_file)
    assert cfg.schema_version == 1


def test_strict_json_rejects_duplicate_keys_and_nan_infinity() -> None:
    with pytest.raises(ConfigError, match="Duplicate JSON key"):
        loads_strict_json('{"a": 1, "a": 2}')
    with pytest.raises(ConfigError, match="Duplicate JSON key"):
        loads_strict_json('{"outer": {"x": 1, "x": 2}}')
    for bad_const in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ConfigError, match="Unsafe non-standard JSON"):
            loads_strict_json(f'{{"x": {bad_const}}}')


def test_config_validation_rejects_invalid_schemas_with_paths() -> None:
    # Unknown top-level key
    d = base_config_dict()
    d["unexpected_section"] = {}
    with pytest.raises(ConfigError, match="<root>.*unexpected_section"):
        parse_config_dict(d)

    # Unknown nested key
    d = base_config_dict()
    d["rules"][0]["match"]["bogus_field"] = 123
    with pytest.raises(ConfigError, match=r"rules\[0\]\.match.*bogus_field"):
        parse_config_dict(d)

    # Bool-as-int mistakes
    d = base_config_dict()
    d["agent"]["poll_interval_ms"] = True
    with pytest.raises(ConfigError, match=r"agent\.poll_interval_ms.*integer"):
        parse_config_dict(d)

    d = base_config_dict()
    d["slots"]["bottom_full"]["width"] = False
    with pytest.raises(ConfigError, match=r"slots\.bottom_full\.width.*integer"):
        parse_config_dict(d)

    # Invalid regex
    d = base_config_dict()
    d["windows"]["primary"] = {"title_regex": "[unclosed"}
    with pytest.raises(ConfigError, match=r"windows\.primary\.title_regex.*invalid regex"):
        parse_config_dict(d)

    # Empty window selector
    d = base_config_dict()
    d["windows"]["primary"] = {"visible_only": True}
    with pytest.raises(ConfigError, match=r"windows\.primary.*at least one"):
        parse_config_dict(d)

    # Whitespace-only selector string
    d = base_config_dict()
    d["windows"]["primary"] = {"title_contains": "   "}
    with pytest.raises(ConfigError, match=r"windows\.primary\.title_contains.*empty"):
        parse_config_dict(d)

    # Dangling slot reference
    d = base_config_dict()
    d["rules"][0]["slot"] = "nonexistent_slot"
    with pytest.raises(ConfigError, match=r"rules\[0\]\.slot.*nonexistent_slot"):
        parse_config_dict(d)

    # Dangling monitor reference
    d = base_config_dict()
    d["slots"]["bottom_full"]["monitor"] = "ghost_monitor"
    with pytest.raises(ConfigError, match=r"slots\.bottom_full\.monitor.*ghost_monitor"):
        parse_config_dict(d)

    # Dangling companion window reference
    d = base_config_dict()
    d["rules"][0]["companions"] = {"ghost_win": "top_full"}
    with pytest.raises(ConfigError, match=r"rules\[0\]\.companions\.ghost_win.*undefined window"):
        parse_config_dict(d)

    # Invalid aspect value
    for bad_aspect in ("16:0", "abc", 0, -1.5, True):
        with pytest.raises(ConfigError):
            parse_aspect_value(bad_aspect, "test.aspect")

    # Normalized bounds > 1.0
    d = base_config_dict()
    d["slots"]["bottom_work"]["x"] = 0.6
    d["slots"]["bottom_work"]["width"] = 0.5
    with pytest.raises(ConfigError, match=r"slots\.bottom_work.*exceeds 1\.0"):
        parse_config_dict(d)

    # Inverted width_min > width_max
    d = base_config_dict()
    d["rules"][0]["match"] = {"width_min": 3840, "width_max": 1920}
    with pytest.raises(ConfigError, match=r"rules\[0\]\.match.*width_min"):
        parse_config_dict(d)

    # Multiple enabled fallback rules
    d = base_config_dict()
    d["rules"].append({"name": "fallback_2", "fallback": True, "slot": "top_full"})
    with pytest.raises(ConfigError, match="at most one enabled fallback"):
        parse_config_dict(d)

    # Fallback rule with match block
    d = base_config_dict()
    d["rules"][1]["match"] = {"width_min": 100}
    with pytest.raises(ConfigError, match="fallback rule must not specify"):
        parse_config_dict(d)

    # signal_lost move_to_slot without slot
    d = base_config_dict()
    d["signal_lost"] = {"action": "move_to_slot"}
    with pytest.raises(ConfigError, match=r"signal_lost\.slot.*required"):
        parse_config_dict(d)

    # Signed negative pixel slot origin MUST be accepted
    d = base_config_dict()
    d["slots"]["neg_slot"] = {
        "monitor": "primary",
        "area": "work_area",
        "units": "pixels",
        "x": -2560,
        "y": -360,
        "width": 2560,
        "height": 700,
        "monitor_relative": False,
    }
    parsed = parse_config_dict(d)
    assert parsed.slots["neg_slot"].x == -2560
    assert parsed.slots["neg_slot"].y == -360


# =============================================================================
# 2. Resolution Parsing & Probe Adapters
# =============================================================================


@pytest.mark.parametrize(
    ("text", "exp_status", "exp_w", "exp_h", "exp_hz"),
    [
        ("3840x1080", "ok", 3840, 1080, None),
        ("3840 × 1080", "ok", 3840, 1080, None),
        ("Elgato 4K Capture Utility - 3840 x 1080 @ 59.94Hz", "ok", 3840, 1080, 59.94),
        ("HDMI Input: 1920x1080p60 locked", "ok", 1920, 1080, 60.0),
        ("Signal 2560x1080 (120 fps)", "ok", 2560, 1080, 120.0),
        ("width=1920 height=540 refresh=60", "ok", 1920, 540, 60.0),
        ("Capture Preview - No Signal (last 3840x1080)", "no_signal", None, None, None),
        ("HDMI signal lost", "no_signal", None, None, None),
        ("Waiting for device...", "unavailable", None, None, None),
    ],
)
def test_parse_resolution_text_variants(
    text: str,
    exp_status: str,
    exp_w: int | None,
    exp_h: int | None,
    exp_hz: float | None,
) -> None:
    st, res, _ = parse_resolution_text(text)
    assert st == exp_status
    if exp_status == "ok":
        assert res is not None
        assert (res.width, res.height) == (exp_w, exp_h)
        assert res.refresh_hz == pytest.approx(exp_hz) if exp_hz is not None else res.refresh_hz is None
    else:
        assert res is None


def test_parse_resolution_mapping_variants() -> None:
    st, res, _ = parse_resolution_mapping({"video": {"w": 3840, "h": 1080, "hz": 120}}, width_key="video.w", height_key="video.h", refresh_key="video.hz")
    assert st == "ok" and res == Resolution(3840, 1080, 120.0)

    st, res, _ = parse_resolution_mapping({"resolution": "2560 × 1080 @ 60Hz"})
    assert st == "ok" and res == Resolution(2560, 1080, 60.0)

    st, res, _ = parse_resolution_mapping({"width": 0, "height": 0})
    assert st == "no_signal" and res is None

    st, res, _ = parse_resolution_mapping({"status": "no_signal", "width": 1920, "height": 1080})
    assert st == "no_signal" and res is None


def test_json_file_probe_fresh_stale_and_no_signal(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"
    cfg = parse_config_dict(
        base_config_dict(
            probe={
                "type": "json_file",
                "path": str(state_file),
                "max_age_ms": 2000,
            }
        )
    )
    probe = build_probe(cfg.probe)

    # Missing file -> unavailable
    r = probe.poll(ProbeContext(now=1.0, wall_time=1000.0))
    assert r.status == "unavailable"

    # Fresh valid file
    state_file.write_text(json.dumps({"width": 3840, "height": 1080, "refresh_hz": 60}), encoding="utf-8")
    os.utime(state_file, (1000.0, 1000.0))
    r = probe.poll(ProbeContext(now=2.0, wall_time=1001.0))
    assert r.status == "ok" and r.resolution == Resolution(3840, 1080, 60.0)

    # Stale file (>2000ms old)
    r = probe.poll(ProbeContext(now=5.0, wall_time=1005.0))
    assert r.status == "unavailable" and "stale" in r.detail

    # Zero resolution -> no_signal
    state_file.write_text(json.dumps({"width": 0, "height": 0}), encoding="utf-8")
    os.utime(state_file, (1006.0, 1006.0))
    r = probe.poll(ProbeContext(now=6.0, wall_time=1006.5))
    assert r.status == "no_signal"


def test_log_tail_probe_glob_and_rotation(tmp_path: Path) -> None:
    log1 = tmp_path / "capture-001.log"
    log1.write_text("startup\nHDMI locked: 1920x1080 @ 60Hz\n", encoding="utf-8")
    os.utime(log1, (1000.0, 1000.0))

    cfg = parse_config_dict(
        base_config_dict(
            probe={
                "type": "log_tail",
                "path": str(tmp_path / "capture-*.log"),
            }
        )
    )
    probe = build_probe(cfg.probe)

    r1 = probe.poll(ProbeContext(now=1.0, wall_time=1001.0))
    assert r1.status == "ok" and r1.resolution == Resolution(1920, 1080, 60.0)

    # Append new resolution line
    with log1.open("a", encoding="utf-8") as fh:
        fh.write("Mode switched: 3840 × 1080 120Hz\n")
    os.utime(log1, (1002.0, 1002.0))
    r2 = probe.poll(ProbeContext(now=2.0, wall_time=1002.0))
    assert r2.status == "ok" and r2.resolution == Resolution(3840, 1080, 120.0)
    # Log rotation to newer file with no signal
    log2 = tmp_path / "capture-002.log"
    log2.write_text("Input disconnected: No Signal\n", encoding="utf-8")
    os.utime(log2, (1010.0, 1010.0))
    r3 = probe.poll(ProbeContext(now=3.0, wall_time=1011.0))
    assert r3.status == "no_signal"


def test_window_title_and_command_and_http_and_chain_probes() -> None:
    # 1. WindowTitleProbe
    cfg_title = parse_config_dict(base_config_dict(probe={"type": "window_title", "window": "primary"}))
    title_probe = build_probe(cfg_title.probe)
    win = make_window(title="Ark Capture - 2560 × 1080 @ 60Hz")
    r = title_probe.poll(ProbeContext(now=1.0, wall_time=1.0, windows={"primary": win}))
    assert r.status == "ok" and r.resolution == Resolution(2560, 1080, 60.0)

    # 2. CommandProbe (no shell, JSON output, timeout test)
    cfg_cmd = parse_config_dict(
        base_config_dict(
            probe={
                "type": "command",
                "args": [sys.executable, "-c", 'import json; print(json.dumps({"width": 3840, "height": 1080, "refresh_hz": 120}))'],
                "timeout_ms": 3000,
                "format": "json",
            }
        )
    )
    cmd_probe = build_probe(cfg_cmd.probe)
    r = cmd_probe.poll(ProbeContext(now=1.0, wall_time=1.0))
    assert r.status == "ok" and r.resolution == Resolution(3840, 1080, 120.0)

    # Timeout guard
    cfg_cmd_to = parse_config_dict(
        base_config_dict(
            probe={
                "type": "command",
                "args": [sys.executable, "-c", "import time; time.sleep(2)"],
                "timeout_ms": 150,
            }
        )
    )
    r_to = build_probe(cfg_cmd_to.probe).poll(ProbeContext(now=1.0, wall_time=1.0))
    assert r_to.status == "error" and "timed out" in r_to.detail

    # 3. HttpJsonProbe (local ephemeral server)
    payload_box = [{"width": 1920, "height": 540, "refresh_hz": 60}]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps(payload_box[0]).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt: str, *_args: Any) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        cfg_http = parse_config_dict(
            base_config_dict(
                probe={"type": "http_json", "url": f"http://127.0.0.1:{port}/status", "timeout_ms": 2000}
            )
        )
        r_http = build_probe(cfg_http.probe).poll(ProbeContext(now=1.0, wall_time=1.0))
        assert r_http.status == "ok" and r_http.resolution == Resolution(1920, 540, 60.0)
    finally:
        srv.shutdown()
        srv.server_close()

    # 4. ChainProbe fallback from unavailable json_file -> window_title
    cfg_chain = parse_config_dict(
        base_config_dict(
            probe={
                "type": "chain",
                "stop_on_no_signal": True,
                "probes": [
                    {"type": "json_file", "path": "/nonexistent/path/capture.json"},
                    {"type": "window_title", "window": "primary"},
                ],
            }
        )
    )
    r_chain = build_probe(cfg_chain.probe).poll(ProbeContext(now=1.0, wall_time=1.0, windows={"primary": win}))
    assert r_chain.status == "ok" and r_chain.resolution == Resolution(2560, 1080, 60.0)


# =============================================================================
# 3. Layout Rules, Monitor Selection, Alignment, Snapping & Clamping (RG-04)
# =============================================================================


def test_rule_matching_priority_aspect_tolerance_and_refresh() -> None:
    cfg = parse_config_dict(
        base_config_dict(
            rules=[
                {
                    "name": "high_refresh_1080p",
                    "priority": 300,
                    "match": {"exact": ["1920x1080"], "refresh_min": 100},
                    "slot": "top_full",
                },
                {
                    "name": "general_1080p",
                    "priority": 200,
                    "match": {"exact": ["1920x1080"]},
                    "slot": "bottom_full",
                },
                {
                    "name": "ultrawide_tol",
                    "priority": 150,
                    "match": {"aspect": "32:9", "aspect_tolerance": 0.02},
                    "slot": "bottom_full",
                },
                {"name": "fallback_rule", "priority": 0, "fallback": True, "slot": "bottom_work"},
            ]
        )
    )

    assert match_rule(Resolution(1920, 1080, 120.0), cfg.rules).name == "high_refresh_1080p"  # type: ignore[union-attr]
    assert match_rule(Resolution(1920, 1080, 60.0), cfg.rules).name == "general_1080p"  # type: ignore[union-attr]
    # Refresh-gated rule does not match when refresh_hz is None
    assert match_rule(Resolution(1920, 1080, None), cfg.rules).name == "general_1080p"  # type: ignore[union-attr]
    # 3840x1088 has aspect 3.5294 vs 3.5556 (0.74% diff <= 2%) -> matches
    assert match_rule(Resolution(3840, 1088), cfg.rules).name == "ultrawide_tol"  # type: ignore[union-attr]
    # 1600x1200 -> fallback
    assert match_rule(Resolution(1600, 1200), cfg.rules).name == "fallback_rule"  # type: ignore[union-attr]


def test_monitor_selectors_and_snapping_and_clamping() -> None:
    m0 = ark_monitor()
    m1 = MonitorInfo(
        id=r"\\.\DISPLAY2",
        index=1,
        primary=False,
        bounds=Rect(-2560, -360, 2560, 1440),
        work_area=Rect(-2560, -360, 2560, 1400),
        friendly_name="Dell U2723QE",
    )
    cfg = parse_config_dict(
        base_config_dict(
            monitors={
                "primary": {"selector": "primary"},
                "by_idx": {"selector": "index", "index": 1},
                "by_name": {"selector": "device_name", "device_name": "Dell"},
                "by_res": {"selector": "resolution", "width": 2560, "height": 1440},
                "by_win": {"selector": "window"},
                "strict_missing": {"selector": "index", "index": 5, "fallback_to_primary": False},
            }
        )
    )
    assert select_monitor(cfg.monitors["primary"], [m0, m1]).id == m0.id
    assert select_monitor(cfg.monitors["by_idx"], [m0, m1]).id == m1.id
    assert select_monitor(cfg.monitors["by_name"], [m0, m1]).id == m1.id
    assert select_monitor(cfg.monitors["by_res"], [m0, m1]).id == m1.id
    left_win = make_window(rect=Rect(-2000, 0, 1280, 720))
    assert select_monitor(cfg.monitors["by_win"], [m0, m1], window=left_win).id == m1.id
    with pytest.raises(LayoutError):
        select_monitor(cfg.monitors["strict_missing"], [m0, m1])

    # Snapping within threshold snaps cleanly to slot edges
    snapped = snap_rect(Rect(4, 1083, 1920, 1080), Rect(0, 1080, 3840, 1080), snap_px=8)
    assert snapped == Rect(0, 1080, 1920, 1080)

    # Clamping with negative coordinates never clamps to 0
    clamped = clamp_rect(Rect(-3000, -500, 1920, 1080), Rect(-2560, -360, 2560, 1400))
    assert clamped == Rect(-2560, -360, 1920, 1080)


# =============================================================================
# 4. Acceptance Scenarios S-01 through S-13 (NeonCaptureAcceptancePlan)
# =============================================================================


def test_s01_cold_start_stacked_bounds_vs_work_area() -> None:
    """S-01: Cold start debounce -> 32:9 bottom slot (monitor bounds vs work_area) + steady-state no-op."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)
    win = make_window(rect=Rect(100, 100, 1280, 720))

    # Subcase A: monitor bounds -> (0, 1080, 3840, 1080)
    cfg = parse_config_dict(base_config_dict())
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    r0 = ctrl.step()
    assert r0.action == "debouncing" and backend.mutation_count == 0
    clock.advance_ms(250)
    r1 = ctrl.step()
    assert r1.action == "debouncing" and backend.mutation_count == 0
    clock.advance_ms(250)  # t=500ms (>= 500ms debounce, 3rd sample >= 2)
    r2 = ctrl.step()
    assert r2.action == "applied" and backend.mutation_count == 1
    assert backend.get_window(win.hwnd).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]
    # Baseline snapshot captured original (100, 100, 1280, 720)
    assert ctrl.snapshots[win.hwnd].rect == Rect(100, 100, 1280, 720)

    clock.advance_ms(250)  # t=750ms steady -> no-op
    r3 = ctrl.step()
    assert r3.action == "noop" and backend.mutation_count == 1

    # Subcase B: work_area slot -> (0, 1056, 3840, 1056) with stretch
    cfg_w = parse_config_dict(
        base_config_dict(
            rules=[
                {
                    "name": "ultrawide_work",
                    "priority": 200,
                    "match": {"exact": ["3840x1080"]},
                    "slot": "bottom_work",
                    "aspect_mode": "stretch",
                }
            ]
        )
    )
    backend_w = SimulatedWindowBackend([ark_monitor(work_h=2112)], [win])
    clock_w = FakeClock(0.0)
    ctrl_w = CaptureAgentController(cfg_w, backend_w, probe=probe, clock=clock_w, manage_pid_file=False)
    ctrl_w.step()
    clock_w.advance_ms(500)
    ctrl_w.step()
    assert backend_w.mutation_count == 1
    assert backend_w.get_window(win.hwnd).rect == Rect(0, 1056, 3840, 1056)  # type: ignore[union-attr]


def test_s02_16_9_in_32_9_four_aspect_modes() -> None:
    """S-02: 1920x1080 (16:9) inside (0, 1080, 3840, 1080) across fit, stretch, passthrough, fill."""
    mon = ark_monitor()
    res = Resolution(1920, 1080)

    def _compute(mode: str, clamp: str = "slot") -> Rect:
        d = base_config_dict()
        d["slots"]["bottom_full"]["aspect_mode"] = mode
        d["slots"]["bottom_full"]["clamp"] = clamp
        cfg = parse_config_dict(d)
        rect, _ = compute_desired_rect(slot=cfg.slots["bottom_full"], monitor=mon, source_resolution=res)
        return rect

    assert _compute("fit", "slot") == Rect(960, 1080, 1920, 1080)
    assert _compute("stretch", "slot") == Rect(0, 1080, 3840, 1080)
    assert _compute("passthrough", "slot") == Rect(960, 1080, 1920, 1080)
    # Fill unclamped overflows vertically preserving 16:9 (3840x2160 centered on y=1080..2160 -> y=540)
    assert _compute("fill", "none") == Rect(0, 540, 3840, 2160)
    # Fill clamped to slot stays strictly inside slot bounds
    assert _compute("fill", "slot") == Rect(0, 1080, 3840, 1080)


def test_s03_hdmi_handshake_intermediates_debounced() -> None:
    """S-03: Transient 0x0 -> 640x480 -> 1920x1080 -> 3840x1080 produces 0 moves."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    win = make_window(rect=Rect(0, 1080, 3840, 1080))
    cfg = parse_config_dict(base_config_dict())
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    # Sequence matching S-03
    probe.set_status("no_signal", "0x0")
    ctrl.step()  # t=0
    clock.advance_ms(200)
    probe.set_ok(640, 480)
    ctrl.step()  # t=200
    clock.advance_ms(200)
    probe.set_ok(1920, 1080)
    ctrl.step()  # t=400
    clock.advance_ms(200)
    probe.set_ok(3840, 1080)
    ctrl.step()  # t=600
    clock.advance_ms(250)
    ctrl.step()  # t=850
    clock.advance_ms(250)
    res_final = ctrl.step()  # t=1100 -> stable 3840x1080 already at (0,1080,3840,1080) -> NOOP
    assert res_final.action == "noop"
    assert backend.mutation_count == 0


def test_s04_signal_lost_hold_then_bios_4_3() -> None:
    """S-04: Sustained no_signal holds placement, then 1024x768 BIOS mode fits to (1200,1080,1440,1080)."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    win = make_window(rect=Rect(0, 1080, 3840, 1080))
    cfg = parse_config_dict(base_config_dict())
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    # Sustained no_signal t=0..1500
    probe.set_status("no_signal", "PC2 rebooting")
    for _ in range(7):
        r = ctrl.step()
        clock.advance_ms(250)
    assert r.action == "signal_lost_hold"
    assert backend.mutation_count == 0

    # BIOS 1024x768 t=1750..2250
    probe.set_ok(1024, 768)
    ctrl.step()  # t=1750
    clock.advance_ms(250)
    ctrl.step()  # t=2000
    clock.advance_ms(250)
    r_bios = ctrl.step()  # t=2250 (500ms stable)
    assert r_bios.action == "applied"
    assert backend.mutation_count == 1
    assert backend.get_window(win.hwnd).rect == Rect(1200, 1080, 1440, 1080)  # type: ignore[union-attr]


def test_s05_negative_monitor_origin() -> None:
    """S-05: Secondary monitor at (-2560, -360, 2560, 1440) preserves negative coords without zero-clamping."""
    mon_left = MonitorInfo(
        id=r"\\.\DISPLAY2",
        index=1,
        primary=False,
        bounds=Rect(-2560, -360, 2560, 1440),
        work_area=Rect(-2560, -360, 2560, 1400),
        friendly_name="MON_LEFT",
    )
    cfg = parse_config_dict(
        base_config_dict(
            monitors={
                "primary": {"selector": "primary"},
                "mon_left": {"selector": "device_name", "device_name": "MON_LEFT", "fallback_to_primary": False},
            },
            slots={
                "left_bottom_fit": {
                    "monitor": "mon_left",
                    "area": "work_area",
                    "units": "normalized",
                    "x": 0.0,
                    "y": 0.5,
                    "width": 1.0,
                    "height": 0.5,
                    "aspect_mode": "fit",
                    "align": "center",
                    "clamp": "display",
                },
                "left_bottom_stretch": {
                    "monitor": "mon_left",
                    "area": "work_area",
                    "units": "normalized",
                    "x": 0.0,
                    "y": 0.5,
                    "width": 1.0,
                    "height": 0.5,
                    "aspect_mode": "stretch",
                    "align": "center",
                    "clamp": "display",
                },
            },
            rules=[
                {"name": "r_left", "match": {"exact": ["2560x720"]}, "slot": "left_bottom_fit"},
            ],
        )
    )
    desired_fit, slot_rect = compute_desired_rect(
        slot=cfg.slots["left_bottom_fit"],
        monitor=mon_left,
        source_resolution=Resolution(2560, 720),
    )
    assert slot_rect == Rect(-2560, 340, 2560, 700)
    assert desired_fit == Rect(-2525, 340, 2489, 700)

    desired_stretch, _ = compute_desired_rect(
        slot=cfg.slots["left_bottom_stretch"],
        monitor=mon_left,
        source_resolution=Resolution(2560, 720),
    )
    assert desired_stretch == Rect(-2560, 340, 2560, 700)


def test_s06_dwm_invisible_border_compensation_and_noop() -> None:
    """S-06: DWM insets (7,0,7,7) expand SetWindowPos once to (-7,1080,3854,1087) and never double-compensate."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)
    margins = FrameMargins(left=7, top=0, right=7, bottom=7)
    win = make_window(rect=Rect(100, 100, 1294, 727), frame_margins=margins)
    cfg = parse_config_dict(base_config_dict())
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    ctrl.step()
    clock.advance_ms(500)
    r1 = ctrl.step()
    assert r1.action == "applied" and backend.mutation_count == 1
    moved = backend.get_window(win.hwnd)
    assert moved is not None
    assert moved.rect == Rect(-7, 1080, 3854, 1087)
    assert moved.visible_rect == Rect(0, 1080, 3840, 1080)

    # Force a fresh move plan evaluation against the already-placed window -> MUST be is_noop (no -14 expansion!)
    plan2 = build_move_plan(
        config=cfg,
        target_name="primary",
        window=moved,
        monitors=[ark_monitor()],
        slot_name="bottom_full",
        rule_name="ultrawide_32_9",
        reason="recheck",
        source_resolution=Resolution(3840, 1080),
    )
    assert plan2.is_noop is True
    assert plan2.apply_rect == Rect(-7, 1080, 3854, 1087)


def test_s07_window_state_guards_min_hung_cloaked_max() -> None:
    """S-07: Minimized/Hung/Cloaked/Maximized(restore=False) -> 0 moves; Maximized(restore=True) restores on exit."""
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)

    # (a) minimized, (b) hung, (c) cloaked
    for kw, expected_action in [
        ({"is_minimized": True}, "skipped_minimized"),
        ({"is_hung": True}, "skipped_hung"),
        ({"is_cloaked": True}, "skipped_cloaked"),
    ]:
        d = base_config_dict()
        # Allow cloaked discovery only for subcase (c) so we also test controller's explicit SKIP_CLOAKED guard!
        if kw.get("is_cloaked"):
            d["windows"]["primary"]["exclude_cloaked"] = False
        cfg = parse_config_dict(d)
        win = make_window(**kw)
        backend = SimulatedWindowBackend([ark_monitor()], [win])
        clock = FakeClock(0.0)
        ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)
        ctrl.step()
        clock.advance_ms(500)
        res = ctrl.step()
        assert res.action == expected_action
        assert backend.mutation_count == 0

    # (c2) Default selector ALSO filters out cloaked windows automatically (0 moves)
    cfg_default = parse_config_dict(base_config_dict())
    backend_cloaked = SimulatedWindowBackend([ark_monitor()], [make_window(is_cloaked=True)])
    ctrl_cl = CaptureAgentController(cfg_default, backend_cloaked, probe=probe, clock=FakeClock(0.0), manage_pid_file=False)
    res_cl = ctrl_cl.step(bypass_debounce=True)
    assert res_cl.action == "missing_window" and backend_cloaked.mutation_count == 0

    # (d) maximized with restore_if_maximized=False -> skipped_maximized (0 moves)
    d_no_restore = base_config_dict()
    d_no_restore["slots"]["bottom_full"]["restore_if_maximized"] = False
    cfg_no_restore = parse_config_dict(d_no_restore)
    win_max = make_window(is_maximized=True, rect=Rect(0, 0, 3840, 2112), normal_rect=Rect(120, 120, 1280, 720))
    backend_d = SimulatedWindowBackend([ark_monitor()], [win_max])
    ctrl_d = CaptureAgentController(cfg_no_restore, backend_d, probe=probe, clock=FakeClock(0.0), manage_pid_file=False)
    res_d = ctrl_d.step(bypass_debounce=True)
    assert res_d.action == "skipped_maximized" and backend_d.mutation_count == 0

    # (e) maximized with restore_if_maximized=True -> unmaximize + move; restore_on_exit restores maximized!
    cfg_restore = parse_config_dict(base_config_dict())
    backend_e = SimulatedWindowBackend([ark_monitor()], [win_max])
    ctrl_e = CaptureAgentController(
        cfg_restore, backend_e, probe=probe, restore_on_exit=True, clock=FakeClock(0.0), manage_pid_file=False
    )
    res_e = ctrl_e.step(bypass_debounce=True)
    assert res_e.action == "applied"
    assert backend_e.unmaximize_count == 1
    assert backend_e.get_window(win_max.hwnd).is_maximized is False  # type: ignore[union-attr]
    restored = ctrl_e.restore_snapshots()
    assert restored == 1
    after_restore = backend_e.get_window(win_max.hwnd)
    assert after_restore is not None
    assert after_restore.is_maximized is True
    assert after_restore.normal_rect == Rect(120, 120, 1280, 720)


def test_s08_client_size_probe_anti_feedback_loop() -> None:
    """S-08: WindowClientProbe stretching 16:9 -> 32:9 MUST NOT oscillate or re-trigger 32:9 rule."""
    clock = FakeClock(0.0)
    cfg = parse_config_dict(
        base_config_dict(
            probe={
                "type": "window_client",
                "window": "primary",
                "ignore_after_agent_move_ms": 2000,
                "self_move_tolerance_px": 8,
            },
            rules=[
                {
                    "name": "rule_16_9_stretch_bottom",
                    "priority": 200,
                    "match": {"aspect": "16:9", "aspect_tolerance": 0.03},
                    "slot": "bottom_full",
                    "aspect_mode": "stretch",
                },
                {
                    "name": "rule_32_9_top",
                    "priority": 200,
                    "match": {"aspect": "32:9", "aspect_tolerance": 0.03},
                    "slot": "top_full",
                    "aspect_mode": "fit",
                },
            ],
        )
    )
    win = make_window(rect=Rect(100, 100, 1920, 1080))
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, clock=clock, manage_pid_file=False)

    # Poll 1 & 2 -> detects 1920x1080 -> moves to bottom_full (0, 1080, 3840, 1080) with stretch!
    ctrl.step()
    clock.advance_ms(500)
    r = ctrl.step()
    assert r.action == "applied"
    assert r.matched_rule == "rule_16_9_stretch_bottom"
    assert backend.mutation_count == 1
    assert backend.get_window(win.hwnd).client_rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]

    # Run 20 subsequent ticks spanning WELL BEYOND the 2000ms grace window (up to t=10.5s):
    # Window client rect is now 3840x1080 (32:9!), yet MUST produce 0 additional moves!
    for _ in range(20):
        clock.advance_ms(500)
        tick_res = ctrl.step()
        assert tick_res.applied_count == 0
    assert backend.mutation_count == 1
    assert backend.get_window(win.hwnd).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]

    # Now simulate a GENUINE external input change: capture app resizes client to 2560x720 (32:9)
    backend.set_window_client_size(win.hwnd, 2560, 720)
    clock.advance_ms(500)
    ctrl.step()
    clock.advance_ms(500)
    r_ext = ctrl.step()
    assert r_ext.action == "applied"
    assert r_ext.matched_rule == "rule_32_9_top"
    assert backend.mutation_count == 2


def test_s09_user_drag_and_manual_reposition_no_fighting() -> None:
    """S-09: Mid-drag yields (0 moves); manual drop stays put until genuine signal change."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)
    cfg = parse_config_dict(
        base_config_dict(
            rules=[
                {"name": "r_32_9", "priority": 200, "match": {"exact": ["3840x1080"]}, "slot": "bottom_full"},
                {"name": "r_16_9", "priority": 200, "match": {"exact": ["1920x1080"]}, "slot": "top_full"},
            ]
        )
    )
    win = make_window(rect=Rect(0, 1080, 3840, 1080))
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    # Settle committed state on 3840x1080
    ctrl.step()
    clock.advance_ms(500)
    assert ctrl.step().action == "noop"

    # t=1000: user starts dragging
    clock.now = 1.0
    backend.update_window(win.hwnd, is_user_dragging=True, rect=Rect(200, 400, 3840, 1080))
    r_drag = ctrl.step()
    assert r_drag.action == "deferred_drag" and backend.mutation_count == 0

    # t=1500: user drops window at custom rect; signal unchanged
    clock.now = 1.5
    backend.update_window(win.hwnd, is_user_dragging=False, rect=Rect(300, 200, 1920, 1080))
    for t_s in (1.5, 2.0, 3.0, 4.0, 5.5):
        clock.now = t_s
        r_hold = ctrl.step()
        assert r_hold.action == "noop"
    assert backend.mutation_count == 0
    assert backend.get_window(win.hwnd).rect == Rect(300, 200, 1920, 1080)  # type: ignore[union-attr]

    # t=7.0: genuine signal transition to 1920x1080 -> applies after debounce!
    probe.set_ok(1920, 1080)
    clock.now = 7.0
    ctrl.step()
    clock.now = 7.5
    r_new = ctrl.step()
    assert r_new.action == "applied" and backend.mutation_count == 1
    assert backend.get_window(win.hwnd).rect == Rect(960, 0, 1920, 1080)  # type: ignore[union-attr]


def test_s10_ambiguous_process_matching_and_viewer_restart() -> None:
    """S-10: Ambiguous process match fails closed (0 moves); disambiguated selector recovers across restart."""
    w_main = make_window(hwnd=0x100, title="OBS 31.0 - Profile", process_name="obs64.exe", pid=700)
    w_proj = make_window(hwnd=0x200, title="Windowed Projector (Source) - Capture", process_name="obs64.exe", pid=700)
    w_tool = make_window(hwnd=0x300, title="OBS Tool", process_name="obs64.exe", pid=700, is_tool_window=True)
    w_zero = make_window(hwnd=0x301, title="OBS Helper", process_name="obs64.exe", pid=700, rect=Rect(0, 0, 0, 0))
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)

    # Subcase A: process_name only with fail_closed -> AMBIGUOUS_TARGET (0 moves!)
    cfg_ambig = parse_config_dict(
        base_config_dict(
            windows={"primary": {"process_name": "obs64.exe", "on_multiple": "fail_closed"}},
        )
    )
    sel_res = resolve_window_selector([w_main, w_proj, w_tool, w_zero], cfg_ambig.windows["primary"])
    assert sel_res.is_ambiguous and len(sel_res.ambiguous_matches) == 2  # tool & zero-area filtered out!
    backend_a = SimulatedWindowBackend([ark_monitor()], [w_main, w_proj, w_tool, w_zero])
    ctrl_a = CaptureAgentController(cfg_ambig, backend_a, probe=probe, clock=FakeClock(0.0), manage_pid_file=False)
    res_a = ctrl_a.step(bypass_debounce=True)
    assert res_a.action == "ambiguous_target" and backend_a.mutation_count == 0

    # Subcase B: title_regex="Projector" -> moves ONLY 0x200
    cfg_disambig = parse_config_dict(
        base_config_dict(
            windows={"primary": {"process_name": "obs64.exe", "title_regex": "Projector", "on_multiple": "fail_closed"}},
        )
    )
    backend_b = SimulatedWindowBackend([ark_monitor()], [w_main, w_proj, w_tool])
    clock_b = FakeClock(0.0)
    ctrl_b = CaptureAgentController(cfg_disambig, backend_b, probe=probe, clock=clock_b, manage_pid_file=False)
    res_b = ctrl_b.step(bypass_debounce=True)
    assert res_b.action == "applied" and backend_b.mutation_count == 1
    assert backend_b.get_window(0x200).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]
    assert backend_b.get_window(0x100).rect == w_main.rect  # type: ignore[union-attr]

    # Subcase C: 0x200 closes and restarts as 0x201 -> acquires 0x201 cleanly and moves it
    backend_b.remove_window(0x200)
    clock_b.advance(0.5)
    assert ctrl_b.step().action == "missing_window"
    w_proj_new = make_window(hwnd=0x201, title="Windowed Projector (Source) - Capture", process_name="obs64.exe", pid=701)
    backend_b.add_window(w_proj_new)
    clock_b.advance(2.0)  # past backoff
    ctrl_b.step()
    clock_b.advance_ms(500)
    res_c = ctrl_b.step()
    assert res_c.action == "applied" and backend_b.mutation_count == 2
    assert backend_b.get_window(0x201).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]
    assert 0x201 in ctrl_b.snapshots


def test_s11_live_config_reload_bad_then_valid(tmp_path: Path) -> None:
    """S-11: Bad/corrupt reload retains v1 with 0 moves; subsequent valid v2 applies top slot."""
    cfg_file = tmp_path / "live.json"
    d1 = base_config_dict()
    d1["agent"]["hot_reload"] = True
    d1["agent"]["reload_check_interval_ms"] = 250
    cfg_file.write_text(json.dumps(d1), encoding="utf-8")

    cfg1 = load_config(cfg_file)
    probe = ScriptedProbe()
    probe.set_ok(3840, 1080)
    win = make_window(rect=Rect(100, 100, 1280, 720))
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    clock = FakeClock(0.0)
    ctrl = CaptureAgentController(
        cfg1, backend, probe=probe, clock=clock, manage_pid_file=False, reconfigure_logging_on_reload=False
    )

    # Apply v1 -> bottom_full (0, 1080, 3840, 1080)
    ctrl.step()
    clock.advance_ms(500)
    assert ctrl.step().action == "applied"
    assert backend.get_window(win.hwnd).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]

    # Write malformed truncated JSON -> reload rejected, v1 retained, 0 moves
    cfg_file.write_text('{"schema_version": 1, "broken": ', encoding="utf-8")
    os.utime(cfg_file, (time.time() + 10, time.time() + 10))
    clock.advance_ms(500)
    r_bad = ctrl.step()
    assert r_bad.reloaded is False
    assert backend.mutation_count == 1
    assert ctrl.config.rules[0].slot == "bottom_full"

    # Write valid v2 (with UTF-8 BOM!) swapping capture rule to top_full (0, 0, 3840, 1080)
    d2 = base_config_dict()
    d2["agent"]["hot_reload"] = True
    d2["agent"]["reload_check_interval_ms"] = 250
    d2["rules"][0]["slot"] = "top_full"
    cfg_file.write_bytes(b"\xef\xbb\xbf" + json.dumps(d2).encode("utf-8"))
    os.utime(cfg_file, (time.time() + 20, time.time() + 20))
    clock.advance_ms(500)
    r_reload = ctrl.step()
    assert r_reload.reloaded is True
    clock.advance_ms(500)
    r_v2 = ctrl.step()
    assert r_v2.action == "applied"
    assert backend.mutation_count == 2
    assert backend.get_window(win.hwnd).rect == Rect(0, 0, 3840, 1080)  # type: ignore[union-attr]


def test_s12_companion_coordination_and_exit_restore_recycled_hwnd() -> None:
    """S-12: Multi-move baseline preserved; exit restores 0xA1 and skips recycled 0xB1 (PID mismatch)."""
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    cfg = parse_config_dict(
        base_config_dict(
            windows={
                "primary": {"title_contains": "Capture", "on_multiple": "fail_closed"},
                "companion": {"title_contains": "HostApp", "on_multiple": "fail_closed", "required": False},
            },
            rules=[
                {
                    "name": "r_wide",
                    "priority": 200,
                    "match": {"exact": ["3840x1080"]},
                    "slot": "bottom_full",
                    "companions": {"companion": {"slot": "top_full", "aspect_mode": "stretch"}},
                },
                {
                    "name": "r_1080p",
                    "priority": 200,
                    "match": {"exact": ["1920x1080"]},
                    "slot": "bottom_full",
                    "aspect_mode": "fit",
                },
            ],
        )
    )
    w_cap = make_window(hwnd=0xA1, title="Capture", process_name="obs64.exe", pid=500, rect=Rect(50, 50, 1280, 720))
    w_comp = make_window(
        hwnd=0xB1,
        title="HostApp",
        process_name="hostapp.exe",
        pid=600,
        rect=Rect(0, 0, 1920, 1080),
        normal_rect=Rect(10, 10, 1600, 900),
        is_maximized=True,
    )
    backend = SimulatedWindowBackend([ark_monitor()], [w_cap, w_comp])
    ctrl = CaptureAgentController(
        cfg, backend, probe=probe, restore_on_exit=True, clock=clock, manage_pid_file=False
    )

    # Move #1: 3840x1080 -> capture bottom, companion top
    probe.set_ok(3840, 1080)
    ctrl.step(bypass_debounce=True)
    assert backend.get_window(0xA1).rect == Rect(0, 1080, 3840, 1080)  # type: ignore[union-attr]
    assert backend.get_window(0xB1).rect == Rect(0, 0, 3840, 1080)  # type: ignore[union-attr]

    # Move #2: 1920x1080 -> capture moves to (960, 1080, 1920, 1080)
    probe.set_ok(1920, 1080)
    clock.advance(1.0)
    ctrl.step(bypass_debounce=True)
    assert backend.get_window(0xA1).rect == Rect(960, 1080, 1920, 1080)  # type: ignore[union-attr]
    # Baseline for 0xA1 MUST remain original (50, 50, 1280, 720), NOT move #1!
    assert ctrl.snapshots[0xA1].rect == Rect(50, 50, 1280, 720)

    # Companion 0xB1 closes and OS recycles HWND 0xB1 to PID 999 notepad.exe!
    w_notepad = make_window(
        hwnd=0xB1, title="Untitled - Notepad", process_name="notepad.exe", pid=999, rect=Rect(400, 400, 800, 600)
    )
    backend.add_window(w_notepad)

    # Exit restore: restores 0xA1 cleanly, SKIPS recycled 0xB1 with 0 touches on notepad.exe!
    restored = ctrl.restore_snapshots()
    assert restored == 1
    assert backend.get_window(0xA1).rect == Rect(50, 50, 1280, 720)  # type: ignore[union-attr]
    assert backend.get_window(0xB1).rect == Rect(400, 400, 800, 600)  # type: ignore[union-attr]
    assert len(backend.restore_history) == 1
    assert backend.restore_history[0].hwnd == 0xA1


def test_s13_pid_file_lifecycle_and_reuse_guard(tmp_path: Path) -> None:
    """S-13: Stale PID cleanup, reused-PID refusal (0 kills), live duplicate-start block, and graceful stop."""
    pid_file = tmp_path / "agent.pid"
    stop_file = tmp_path / "agent.pid.stop"

    def _write_pid(pid: int, ct: int, exe: str = "python.exe") -> None:
        rec = PidRecord(
            pid=pid,
            create_time=ct,
            exe=exe,
            cmdline="python.exe ark_capture_agent.py --config test.json",
            started_at="2026-11-26T00:00:00Z",
            stop_file=str(stop_file),
        )
        pid_file.write_text(json.dumps(rec.to_dict()), encoding="utf-8")

    # Subcase A: stale dead PID 4242 -> stop cleans file cleanly, start replaces file
    _write_pid(4242, 1000)
    insp_a = FakeProcessInspector(processes={})
    res_a = stop_agent_by_pid_file(pid_file, stop_file, insp_a)
    assert res_a.ok and res_a.status == "CLEANED_STALE" and not pid_file.exists() and insp_a.killed_pids == []

    _write_pid(4242, 1000)
    claimed = acquire_pid_file(pid_file, stop_file, None, insp_a)
    assert claimed.pid == insp_a.current_identity().pid

    # Subcase B: OS reused PID 4242 for chrome.exe (create_time=2000) -> stop REFUSES kill!
    _write_pid(4242, 1000)
    insp_b = FakeProcessInspector(
        processes={
            4242: ProcessIdentity(pid=4242, create_time=2000, exe="chrome.exe", cmdline="chrome.exe --profile-directory=Default")
        }
    )
    res_b = stop_agent_by_pid_file(pid_file, stop_file, insp_b, force=True)
    assert not res_b.ok and res_b.status == "IDENTITY_MISMATCH" and insp_b.killed_pids == []
    # Start treats reused PID as stale and overwrites without killing chrome.exe
    claimed_b = acquire_pid_file(pid_file, stop_file, None, insp_b)
    assert claimed_b.pid == insp_b.current_identity().pid and insp_b.killed_pids == []

    # Subcase C: Genuine live agent 4242 -> second start refuses (ALREADY_RUNNING); graceful stop works!
    _write_pid(4242, 1000)
    live_agent = ProcessIdentity(
        pid=4242,
        create_time=1000,
        exe="python.exe",
        cmdline="python.exe ark_capture_agent.py --config test.json",
    )

    def _simulate_graceful_exit(pid: int) -> None:
        if stop_file.exists() and pid == 4242:
            insp_c.processes.pop(4242, None)

    insp_c = FakeProcessInspector(processes={4242: live_agent}, on_stop_poll=_simulate_graceful_exit)
    assert check_pid_status(pid_file, insp_c).status == "running"
    with pytest.raises(AgentAlreadyRunningError, match="ALREADY_RUNNING"):
        acquire_pid_file(pid_file, stop_file, None, insp_c)

    res_c = stop_agent_by_pid_file(pid_file, stop_file, insp_c, timeout_s=2.0, sleeper=lambda _s: None)
    assert res_c.ok and res_c.status == "STOPPED_GRACEFULLY" and insp_c.killed_pids == []
    assert not pid_file.exists()


# =============================================================================
# 5. Dry-Run Barrier, Cooldown, UIPI Backoff, Logging & CLI Safety (RG-02, RG-16)
# =============================================================================


def test_dry_run_guard_barrier_and_cli_simulation_zero_mutations(capsys: pytest.CaptureFixture[str]) -> None:
    # Direct barrier test: DryRunGuardBackend never mutates inner backend even if move/restore called directly
    win = make_window()
    inner = SimulatedWindowBackend([ark_monitor()], [win], dry_run=False)
    barrier = DryRunGuardBackend(inner)
    cfg = parse_config_dict(base_config_dict())
    plan = build_move_plan(
        config=cfg,
        target_name="primary",
        window=win,
        monitors=[ark_monitor()],
        slot_name="bottom_full",
        rule_name="ultrawide_32_9",
        reason="test",
        source_resolution=Resolution(3840, 1080),
    )
    res = barrier.move_window(plan)
    assert res.ok and not res.mutated
    assert inner.mutation_count == 0 and barrier.suppressed_moves == 1

    # End-to-end CLI simulation in --dry-run (standalone demo config)
    rc = cli_main(
        [
            "--config",
            str(AGENT_DIR / "simulation.ark-demo.example.json"),
            "--simulate",
            "--dry-run",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry-run"
    assert out["backend_mutations"] == 0
    assert out["applied_moves"] == 0
    assert out["planned_moves"] >= 8
    rules_seen = [t["rule"] for t in out["transitions"]]
    assert "ark_3840x1080_top_ultrawide" in rules_seen
    assert "ark_1920x540_half_ultrawide_bottom" in rules_seen
    assert "fallback_default" in rules_seen
    assert "__signal_lost__" in rules_seen

    # End-to-end CLI simulation applying config.ark-stacked.example.json against demo scenario in --dry-run
    rc2 = cli_main(
        [
            "--config",
            str(AGENT_DIR / "config.ark-stacked.example.json"),
            "--simulate",
            str(AGENT_DIR / "simulation.ark-demo.example.json"),
            "--dry-run",
            "--json",
        ]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["backend_mutations"] == 0
    assert out2["planned_moves"] >= 7


def test_cooldown_and_uipi_access_denied_backoff() -> None:
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    cfg = parse_config_dict(
        base_config_dict(
            agent={
                "poll_interval_ms": 250,
                "debounce_samples": 1,
                "debounce_ms": 0,
                "cooldown_ms": 2000,
                "missing_window_backoff_ms": 1000,
                "missing_window_max_backoff_ms": 4000,
                "hot_reload": False,
                "pid_file": None,
            },
            rules=[
                {"name": "r1", "match": {"exact": ["3840x1080"]}, "slot": "bottom_full"},
                {"name": "r2", "match": {"exact": ["1920x1080"]}, "slot": "top_full"},
            ],
        )
    )
    win = make_window()
    backend = SimulatedWindowBackend([ark_monitor()], [win])
    ctrl = CaptureAgentController(cfg, backend, probe=probe, clock=clock, manage_pid_file=False)

    # Move 1 at t=0
    probe.set_ok(3840, 1080)
    assert ctrl.step().action == "applied"

    # Transition to 1920x1080 at t=0.5 -> deferred by cooldown (2000ms)
    probe.set_ok(1920, 1080)
    clock.advance(0.5)
    assert ctrl.step().action == "cooldown"
    assert backend.mutation_count == 1

    # Once cooldown passes at t=2.0 -> applies!
    clock.advance(1.5)
    assert ctrl.step().action == "applied"
    assert backend.mutation_count == 2

    # UIPI ERROR_ACCESS_DENIED (5) triggers exponential backoff instead of tight-loop retries
    backend.set_access_denied(win.hwnd, True)
    probe.set_ok(3840, 1080)
    clock.advance(3.0)  # t=5.0
    r_uipi = ctrl.step()
    assert r_uipi.action == "move_failed" and "UIPI_ACCESS_DENIED" in r_uipi.detail

    # At t=5.5 (inside 1000ms backoff) -> short-circuits without hammering backend
    clock.advance(0.5)
    r_backoff = ctrl.step()
    assert r_backoff.action == "move_failed" and "backoff" in r_backoff.detail


def test_rotating_json_logging_and_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log_path = tmp_path / "logs" / "agent.log"
    cfg = parse_config_dict(
        base_config_dict(
            logging={
                "level": "INFO",
                "file": str(log_path),
                "max_bytes": 4096,
                "backup_count": 2,
                "json_format": True,
                "console": False,
            }
        )
    )
    logger = configure_logging(cfg.logging)
    try:
        log_event(logger, 20, "TEST_EVENT", "hello structured", rule="r1")
    finally:
        close_logger_handlers(logger)
    line = log_path.read_text(encoding="utf-8").strip()
    rec = json.loads(line)
    assert rec["event"] == "TEST_EVENT"
    assert rec["fields"]["rule"] == "r1"

    # CLI exit codes: 0 for valid config, 2 for invalid config
    assert cli_main(["--validate-config", str(AGENT_DIR / "config.ark-stacked.example.json")]) == 0
    _ = capsys.readouterr()
    bad_cfg = tmp_path / "bad.json"
    bad_cfg.write_text('{"schema_version": 99}', encoding="utf-8")
    assert cli_main(["--validate-config", str(bad_cfg)]) == 2
    _ = capsys.readouterr()

    # --list-monitors and --list-windows work in --simulate mode on Linux/WSL
    assert (
        cli_main(
            [
                "--config",
                str(AGENT_DIR / "simulation.ark-demo.example.json"),
                "--simulate",
                "--list-monitors",
                "--json",
            ]
        )
        == 0
    )
    mons = json.loads(capsys.readouterr().out)
    assert len(mons) == 2 and mons[1]["bounds"]["x"] == -2560
    assert __version__ == "1.0.0"


def test_elgato_4k_pro_device_presence_filtering_and_safe_absent_startup(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. Strict config validation for capture_device
    with pytest.raises(ConfigError, match="capture_device"):
        parse_config_dict(base_config_dict(capture_device={"unknown_flag": True}))
    with pytest.raises(ConfigError, match="capture_device.friendly_name_patterns"):
        parse_config_dict(base_config_dict(capture_device={"friendly_name_patterns": ["[unclosed"]}))
    with pytest.raises(ConfigError, match="capture_device.enabled"):
        parse_config_dict(base_config_dict(capture_device={"enabled": "yes"}))

    # 2. Configurable Elgato 4K Pro matching + always ignoring OBS Virtual Camera
    cfg = parse_config_dict(base_config_dict())
    raw_devices = [
        CaptureDeviceInfo(friendly_name="OBS Virtual Camera", source="win32_dshow_clsid", present=True),
        CaptureDeviceInfo(friendly_name="Game Capture 4K Pro (PCIe)", source="win32_ks_capture", present=True),
        CaptureDeviceInfo(friendly_name="USB Webcam 1080p", source="win32_ks_capture", present=True),
        CaptureDeviceInfo(friendly_name="Elgato Game Capture 4K Pro", source="win32_ks_capture", present=False),
    ]
    check = evaluate_capture_devices(
        raw_devices,
        cfg.capture_device.friendly_name_patterns,
        cfg.capture_device.exclude_name_patterns,
    )
    assert check.target_present is True
    assert [d.friendly_name for d in check.matched_devices] == ["Game Capture 4K Pro (PCIe)"]
    assert [d.friendly_name for d in check.ignored_devices] == ["OBS Virtual Camera"]

    # Even with wildcard include pattern, OBS Virtual Camera remains excluded
    broad_cfg = parse_config_dict(
        base_config_dict(
            capture_device={
                "friendly_name_patterns": [".*"],
                "exclude_name_patterns": ["OBS\\s*Virtual\\s*Camera"],
            }
        )
    )
    check_broad = evaluate_capture_devices(
        [CaptureDeviceInfo(friendly_name="OBS Virtual Camera", source="win32_dshow_clsid", present=True)],
        broad_cfg.capture_device.friendly_name_patterns,
        broad_cfg.capture_device.exclude_name_patterns,
    )
    assert check_broad.target_present is False
    assert len(check_broad.ignored_devices) == 1

    # 3. Safe startup when Elgato 4K Pro is absent (only OBS Virtual Camera present)
    clock = FakeClock(0.0)
    probe = ScriptedProbe()
    backend = SimulatedWindowBackend([ark_monitor()], [])
    with caplog.at_level("INFO"):
        ctrl = CaptureAgentController(
            cfg,
            backend,
            probe=probe,
            clock=clock,
            wall_clock=clock,
            manage_pid_file=False,
            device_enumerator=lambda: [
                CaptureDeviceInfo(friendly_name="OBS Virtual Camera", source="simulated", present=True)
            ],
        )
    assert ctrl.last_device_check is not None
    assert ctrl.last_device_check.target_present is False
    assert [d.friendly_name for d in ctrl.last_device_check.ignored_devices] == ["OBS Virtual Camera"]
    # Controller still runs safely when capture device and viewer window are absent
    probe.set_status("unavailable", "waiting")
    tick = ctrl.step()
    assert tick.action == "missing_window"

    # 4. CLI --list-capture-devices against simulation.ark-demo.example.json
    rc = cli_main(
        [
            "--simulate",
            str(AGENT_DIR / "simulation.ark-demo.example.json"),
            "--list-capture-devices",
            "--json",
        ]
    )
    assert rc == 0
    dev_json = json.loads(capsys.readouterr().out)
    assert dev_json["target_present"] is True
    assert dev_json["matched_count"] == 1
    assert dev_json["ignored_count"] == 1
    by_name = {d["friendly_name"]: d for d in dev_json["devices"]}
    assert by_name["Elgato Game Capture 4K Pro"]["matched"] is True
    assert by_name["OBS Virtual Camera"]["ignored"] is True

    # 5. Simulation targets OBS Windowed Projector (hwnd=65537) and NEVER targets main OBS Studio window (hwnd=65536)
    rc2 = cli_main(
        [
            "--simulate",
            str(AGENT_DIR / "simulation.ark-demo.example.json"),
            "--dry-run",
            "--json",
        ]
    )
    assert rc2 == 0
    sim_json = json.loads(capsys.readouterr().out)
    planned_hwnds = {p["hwnd"] for t in sim_json["transitions"] for p in t["plans"]}
    assert 65537 in planned_hwnds
    assert 65536 not in planned_hwnds
