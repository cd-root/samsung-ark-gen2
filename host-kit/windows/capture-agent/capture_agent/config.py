"""Strict JSON configuration loader, schema validator, and typed config models."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Literal, get_args

from .device_discovery import (
    CaptureDeviceInfo,
    DEFAULT_CAPTURE_EXCLUDE_PATTERNS,
    DEFAULT_CAPTURE_INCLUDE_PATTERNS,
)
from .models import (
    AlignMode,
    AspectMode,
    ClampMode,
    DisplayAreaMode,
    FrameCompensationMode,
    FrameMargins,
    MonitorInfo,
    ProbeStatus,
    Rect,
    SignalLostAction,
    WindowInfo,
)

MonitorSelectorKind = Literal["primary", "index", "device_name", "resolution", "window"]
SlotUnits = Literal["pixels", "normalized"]
ProbeType = Literal[
    "json_file",
    "log_tail",
    "window_title",
    "window_client",
    "command",
    "http_json",
    "replay",
    "chain",
]
CommandFormat = Literal["auto", "json", "regex"]
LogLevelName = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
WindowAmbiguityPolicy = Literal["fail_closed", "prefer_largest", "first"]

_VALID_ASPECT_MODES = set(get_args(AspectMode))
_VALID_ALIGN_MODES = set(get_args(AlignMode))
_VALID_CLAMP_MODES = set(get_args(ClampMode))
_VALID_FRAME_MODES = set(get_args(FrameCompensationMode))
_VALID_DISPLAY_AREAS = set(get_args(DisplayAreaMode))
_VALID_SIGNAL_LOST_ACTIONS = set(get_args(SignalLostAction))
_VALID_PROBE_STATUSES = set(get_args(ProbeStatus))
_VALID_MONITOR_SELECTORS = set(get_args(MonitorSelectorKind))
_VALID_SLOT_UNITS = set(get_args(SlotUnits))
_VALID_PROBE_TYPES = set(get_args(ProbeType))
_VALID_COMMAND_FORMATS = set(get_args(CommandFormat))
_VALID_LOG_LEVELS = set(get_args(LogLevelName))
_VALID_AMBIGUITY_POLICIES = set(get_args(WindowAmbiguityPolicy))
_EXACT_RES_RE = re.compile(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$")
_ASPECT_RATIO_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*[:/]\s*([0-9]+(?:\.[0-9]+)?)\s*$")

MAX_CHAIN_DEPTH = 8


class ConfigError(ValueError):
    """Raised when a configuration file or dictionary fails strict validation."""


class _DuplicateKeyError(ConfigError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> Any:
    raise ConfigError(f"Unsafe non-standard JSON numeric constant: {token!r}")


def loads_strict_json(raw_text: str, source_label: str = "<string>") -> Any:
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity literals."""
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except ConfigError as exc:
        raise ConfigError(f"{source_label}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{source_label}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc


# --- Typed configuration dataclasses ---


@dataclass(frozen=True)
class PaddingConfig:
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0


@dataclass(frozen=True)
class AgentConfig:
    poll_interval_ms: int = 500
    debounce_samples: int = 2
    debounce_ms: int = 600
    cooldown_ms: int = 1500
    position_tolerance_px: int = 4
    missing_window_backoff_ms: int = 1000
    missing_window_max_backoff_ms: int = 10000
    hot_reload: bool = True
    reload_check_interval_ms: int = 2000
    restore_on_exit: bool = False
    pid_file: Path | None = None
    stop_file: Path | None = None
    skip_when_minimized: bool = True
    skip_when_user_dragging: bool = True
    user_drag_cooldown_ms: int = 5000
    hung_window_timeout_ms: int = 250
    dry_run: bool = False

@dataclass(frozen=True)
class LoggingConfig:
    level: LogLevelName = "INFO"
    file: Path | None = None
    max_bytes: int = 5 * 1024 * 1024
    backup_count: int = 3
    json_format: bool = False
    console: bool = True


@dataclass(frozen=True)
class MonitorSelectorConfig:
    name: str
    selector: MonitorSelectorKind = "primary"
    index: int | None = None
    device_name: str | None = None
    device_name_regex: re.Pattern[str] | None = None
    width: int | None = None
    height: int | None = None
    tolerance_px: int = 0
    fallback_to_primary: bool = True


@dataclass(frozen=True)
class WindowSelectorConfig:
    name: str
    title_contains: str | None = None
    title_regex: re.Pattern[str] | None = None
    process_name: str | None = None
    class_name: str | None = None
    class_regex: re.Pattern[str] | None = None
    exclude_title_regex: re.Pattern[str] | None = None
    visible_only: bool = True
    include_minimized: bool = True
    exclude_cloaked: bool = True
    exclude_tool_windows: bool = True
    exclude_owned_windows: bool = True
    exclude_zero_area: bool = True
    on_multiple: WindowAmbiguityPolicy = "fail_closed"
    required: bool = True

@dataclass(frozen=True)
class ReplayEventConfig:
    status: ProbeStatus
    width: int | None = None
    height: int | None = None
    refresh_hz: float | None = None
    detail: str = ""
    repeat: int = 1
    delay_ms: int = 0


@dataclass(frozen=True)
class ProbeConfig:
    type: ProbeType
    # json_file / log_tail / replay
    path: Path | None = None
    raw_path: str | None = None
    # json_file / command / http_json key paths
    width_key: str = "width"
    height_key: str = "height"
    refresh_key: str | None = "refresh_hz"
    resolution_key: str | None = "resolution"
    status_key: str | None = "status"
    max_age_ms: int | None = None
    # log_tail / window_title / command
    patterns: tuple[re.Pattern[str], ...] = ()
    no_signal_patterns: tuple[re.Pattern[str], ...] = ()
    max_bytes: int = 65536
    encoding: str = "utf-8"
    # window_title / window_client
    window: str = "primary"
    use_visible_rect_fallback: bool = True
    ignore_after_agent_move_ms: int = 2500
    self_move_tolerance_px: int = 8
    min_width: int = 160
    min_height: int = 90
    # command
    args: tuple[str, ...] = ()
    timeout_ms: int = 3000
    cwd: Path | None = None
    format: CommandFormat = "auto"
    # http_json
    url: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    # replay
    events: tuple[ReplayEventConfig, ...] = ()
    loop: bool = False
    # chain
    probes: tuple[ProbeConfig, ...] = ()
    stop_on_no_signal: bool = True


@dataclass(frozen=True)
class SlotConfig:
    name: str
    monitor: str
    area: DisplayAreaMode
    units: SlotUnits
    x: float
    y: float
    width: float
    height: float
    monitor_relative: bool = True
    padding: PaddingConfig = field(default_factory=PaddingConfig)
    aspect_mode: AspectMode = "fit"
    align: AlignMode = "center"
    snap_px: int = 0
    clamp: ClampMode = "display"
    frame_compensation: FrameCompensationMode = "dwm"
    topmost: bool | None = None
    restore_if_maximized: bool = True


@dataclass(frozen=True)
class MatchConfig:
    exact: tuple[tuple[int, int], ...] = ()
    width_min: int | None = None
    width_max: int | None = None
    height_min: int | None = None
    height_max: int | None = None
    aspect: float | None = None
    aspect_min: float | None = None
    aspect_max: float | None = None
    aspect_tolerance: float = 0.03
    refresh_min: float | None = None
    refresh_max: float | None = None


@dataclass(frozen=True)
class CompanionPlacementConfig:
    window_name: str
    slot: str
    aspect_mode: AspectMode | None = None
    align: AlignMode | None = None
    topmost: bool | None = None
    required: bool | None = None


@dataclass(frozen=True)
class RuleConfig:
    name: str
    slot: str
    enabled: bool = True
    priority: int = 100
    fallback: bool = False
    match: MatchConfig | None = None
    aspect_mode: AspectMode | None = None
    align: AlignMode | None = None
    topmost: bool | None = None
    companions: tuple[CompanionPlacementConfig, ...] = ()


@dataclass(frozen=True)
class SignalLostConfig:
    action: SignalLostAction = "hold"
    slot: str | None = None
    companions: tuple[CompanionPlacementConfig, ...] = ()
    debounce_samples: int = 3
    debounce_ms: int = 2000


@dataclass(frozen=True)
class CaptureDeviceConfig:
    """Read-only DirectShow/WDM capture device presence check configuration."""

    enabled: bool = True
    friendly_name_patterns: tuple[re.Pattern[str], ...] = tuple(
        re.compile(p, re.IGNORECASE) for p in DEFAULT_CAPTURE_INCLUDE_PATTERNS
    )
    exclude_name_patterns: tuple[re.Pattern[str], ...] = tuple(
        re.compile(p, re.IGNORECASE) for p in DEFAULT_CAPTURE_EXCLUDE_PATTERNS
    )
    warn_if_absent: bool = True


@dataclass(frozen=True)
class SimulationConfig:
    monitors: tuple[MonitorInfo, ...]
    windows: tuple[WindowInfo, ...]
    capture_devices: tuple[CaptureDeviceInfo, ...] = ()
    max_ticks: int | None = None
    tick_step_ms: int | None = None


@dataclass(frozen=True)
class AppConfig:
    schema_version: int
    agent: AgentConfig
    logging: LoggingConfig
    monitors: dict[str, MonitorSelectorConfig]
    windows: dict[str, WindowSelectorConfig]
    probe: ProbeConfig
    slots: dict[str, SlotConfig]
    rules: tuple[RuleConfig, ...]
    signal_lost: SignalLostConfig
    capture_device: CaptureDeviceConfig = field(default_factory=CaptureDeviceConfig)
    simulation: SimulationConfig | None = None
    config_path: Path | None = None
    base_dir: Path = field(default_factory=Path.cwd)
# --- Primitive strict validators ---


def _reject_unknown_keys(obj: dict[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        keys_str = ", ".join(repr(k) for k in unknown)
        raise ConfigError(f"{path}: unknown key(s): {keys_str}")


def _expect_dict(val: Any, path: str) -> dict[str, Any]:
    if not isinstance(val, dict):
        raise ConfigError(f"{path}: expected object, got {type(val).__name__}")
    return val


def _expect_list(val: Any, path: str) -> list[Any]:
    if not isinstance(val, list):
        raise ConfigError(f"{path}: expected array, got {type(val).__name__}")
    return val


def _expect_bool(val: Any, path: str) -> bool:
    if not isinstance(val, bool):
        raise ConfigError(f"{path}: expected boolean, got {type(val).__name__}")
    return val


def _expect_int(
    val: Any,
    path: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ConfigError(f"{path}: expected integer, got {type(val).__name__} ({val!r})")
    if min_val is not None and val < min_val:
        raise ConfigError(f"{path}: value {val} is below minimum {min_val}")
    if max_val is not None and val > max_val:
        raise ConfigError(f"{path}: value {val} exceeds maximum {max_val}")
    return val


def _expect_float(
    val: Any,
    path: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ConfigError(f"{path}: expected number, got {type(val).__name__} ({val!r})")
    fval = float(val)
    if not math.isfinite(fval):
        raise ConfigError(f"{path}: expected finite number, got {val!r}")
    if min_val is not None:
        if strict_min and fval <= min_val:
            raise ConfigError(f"{path}: value {fval} must be > {min_val}")
        if not strict_min and fval < min_val:
            raise ConfigError(f"{path}: value {fval} must be >= {min_val}")
    if max_val is not None:
        if strict_max and fval >= max_val:
            raise ConfigError(f"{path}: value {fval} must be < {max_val}")
        if not strict_max and fval > max_val:
            raise ConfigError(f"{path}: value {fval} must be <= {max_val}")
    return fval


def _expect_nonempty_str(val: Any, path: str) -> str:
    if not isinstance(val, str):
        raise ConfigError(f"{path}: expected string, got {type(val).__name__}")
    if not val.strip():
        raise ConfigError(f"{path}: string must not be empty or whitespace-only")
    return val


def _expect_optional_nonempty_str(val: Any, path: str) -> str | None:
    if val is None:
        return None
    return _expect_nonempty_str(val, path)


def _expect_enum(val: Any, valid: set[str], path: str) -> str:
    s = _expect_nonempty_str(val, path)
    if s not in valid:
        allowed = ", ".join(sorted(valid))
        raise ConfigError(f"{path}: invalid value {s!r}; expected one of: {allowed}")
    return s


def _compile_regex(val: Any, path: str, *, flags: int = re.IGNORECASE) -> re.Pattern[str]:
    pattern = _expect_nonempty_str(val, path)
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        raise ConfigError(f"{path}: invalid regex {pattern!r}: {exc}") from exc


def _compile_regex_list(val: Any, path: str, *, flags: int = re.IGNORECASE) -> tuple[re.Pattern[str], ...]:
    items = _expect_list(val, path)
    compiled: list[re.Pattern[str]] = []
    for idx, item in enumerate(items):
        compiled.append(_compile_regex(item, f"{path}[{idx}]", flags=flags))
    return tuple(compiled)


def _resolve_path(raw: str, base_dir: Path) -> Path:
    expanded = os.path.expandvars(raw)
    p = Path(expanded).expanduser()
    if p.is_absolute():
        return p
    return (base_dir / p).resolve()


def parse_aspect_value(value: Any, path: str) -> float:
    """Parse an aspect ratio from a positive finite number or ratio string ('32:9', '16/9', '1.778')."""
    if isinstance(value, bool):
        raise ConfigError(f"{path}: expected aspect ratio number or string, got bool")
    if isinstance(value, (int, float)):
        ratio = _expect_float(value, path, min_val=0.0, strict_min=True, max_val=100.0)
        return ratio
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ConfigError(f"{path}: aspect ratio string must not be empty")
        m = _ASPECT_RATIO_RE.match(text)
        if m:
            num = float(m.group(1))
            den = float(m.group(2))
            if not math.isfinite(num) or not math.isfinite(den) or num <= 0 or den <= 0:
                raise ConfigError(f"{path}: invalid aspect ratio {value!r}; numerator and denominator must be > 0")
            ratio = num / den
            if not math.isfinite(ratio) or ratio <= 0 or ratio > 100.0:
                raise ConfigError(f"{path}: aspect ratio {value!r} out of valid range (0, 100]")
            return ratio
        try:
            ratio = float(text)
        except ValueError as exc:
            raise ConfigError(
                f"{path}: invalid aspect ratio {value!r}; expected positive number or 'W:H' ratio"
            ) from exc
        if not math.isfinite(ratio) or ratio <= 0 or ratio > 100.0:
            raise ConfigError(f"{path}: aspect ratio {value!r} out of valid range (0, 100]")
        return ratio
    raise ConfigError(f"{path}: expected aspect ratio number or string, got {type(value).__name__}")


def parse_exact_resolution(value: Any, path: str) -> tuple[int, int]:
    """Parse an exact resolution from 'WxH', [W, H], or {'width': W, 'height': H}."""
    if isinstance(value, str):
        m = _EXACT_RES_RE.match(value)
        if not m:
            raise ConfigError(f"{path}: invalid resolution string {value!r}; expected 'WIDTHxHEIGHT'")
        w = int(m.group(1))
        h = int(m.group(2))
        if w <= 0 or h <= 0 or w > 32768 or h > 32768:
            raise ConfigError(f"{path}: resolution dimensions {w}x{h} out of valid range 1..32768")
        return (w, h)
    if isinstance(value, list):
        if len(value) != 2:
            raise ConfigError(f"{path}: resolution array must have length 2 [width, height]")
        w = _expect_int(value[0], f"{path}[0]", min_val=1, max_val=32768)
        h = _expect_int(value[1], f"{path}[1]", min_val=1, max_val=32768)
        return (w, h)
    if isinstance(value, dict):
        _reject_unknown_keys(value, {"width", "height"}, path)
        if "width" not in value or "height" not in value:
            raise ConfigError(f"{path}: resolution object requires both 'width' and 'height'")
        w = _expect_int(value["width"], f"{path}.width", min_val=1, max_val=32768)
        h = _expect_int(value["height"], f"{path}.height", min_val=1, max_val=32768)
        return (w, h)
    raise ConfigError(
        f"{path}: expected resolution string 'WxH', [W, H], or {{width, height}}, got {type(value).__name__}"
    )


# --- Section parsers ---


def _parse_agent(raw: Any, base_dir: Path) -> AgentConfig:
    if raw is None:
        pid_path = _resolve_path("logs/capture-agent.pid", base_dir)
        return AgentConfig(pid_file=pid_path, stop_file=Path(f"{pid_path}.stop"))
    obj = _expect_dict(raw, "agent")
    _reject_unknown_keys(
        obj,
        {
            "poll_interval_ms",
            "debounce_samples",
            "debounce_ms",
            "cooldown_ms",
            "position_tolerance_px",
            "missing_window_backoff_ms",
            "missing_window_max_backoff_ms",
            "hot_reload",
            "reload_check_interval_ms",
            "restore_on_exit",
            "pid_file",
            "stop_file",
            "skip_when_minimized",
            "skip_when_user_dragging",
            "user_drag_cooldown_ms",
            "hung_window_timeout_ms",
            "dry_run",
        },
        "agent",
    )

    poll_interval_ms = _expect_int(obj.get("poll_interval_ms", 500), "agent.poll_interval_ms", min_val=50, max_val=60000)
    debounce_samples = _expect_int(obj.get("debounce_samples", 2), "agent.debounce_samples", min_val=1, max_val=50)
    debounce_ms = _expect_int(obj.get("debounce_ms", 600), "agent.debounce_ms", min_val=0, max_val=60000)
    cooldown_ms = _expect_int(obj.get("cooldown_ms", 1500), "agent.cooldown_ms", min_val=0, max_val=120000)
    position_tolerance_px = _expect_int(
        obj.get("position_tolerance_px", 4), "agent.position_tolerance_px", min_val=0, max_val=500
    )
    missing_backoff = _expect_int(
        obj.get("missing_window_backoff_ms", 1000), "agent.missing_window_backoff_ms", min_val=100, max_val=60000
    )
    missing_max_backoff = _expect_int(
        obj.get("missing_window_max_backoff_ms", 10000),
        "agent.missing_window_max_backoff_ms",
        min_val=100,
        max_val=300000,
    )
    if missing_max_backoff < missing_backoff:
        raise ConfigError(
            "agent.missing_window_max_backoff_ms: must be >= agent.missing_window_backoff_ms "
            f"({missing_max_backoff} < {missing_backoff})"
        )
    hot_reload = _expect_bool(obj.get("hot_reload", True), "agent.hot_reload")
    reload_check_interval_ms = _expect_int(
        obj.get("reload_check_interval_ms", 2000), "agent.reload_check_interval_ms", min_val=250, max_val=60000
    )
    restore_on_exit = _expect_bool(obj.get("restore_on_exit", False), "agent.restore_on_exit")

    if "pid_file" in obj:
        raw_pid = _expect_optional_nonempty_str(obj["pid_file"], "agent.pid_file")
        pid_file = _resolve_path(raw_pid, base_dir) if raw_pid is not None else None
    else:
        pid_file = _resolve_path("logs/capture-agent.pid", base_dir)

    if "stop_file" in obj:
        raw_stop = _expect_optional_nonempty_str(obj["stop_file"], "agent.stop_file")
        stop_file = _resolve_path(raw_stop, base_dir) if raw_stop is not None else None
    else:
        stop_file = Path(f"{pid_file}.stop") if pid_file is not None else None

    skip_when_minimized = _expect_bool(obj.get("skip_when_minimized", True), "agent.skip_when_minimized")
    skip_when_user_dragging = _expect_bool(
        obj.get("skip_when_user_dragging", True), "agent.skip_when_user_dragging"
    )
    user_drag_cooldown_ms = _expect_int(
        obj.get("user_drag_cooldown_ms", 5000), "agent.user_drag_cooldown_ms", min_val=0, max_val=300000
    )
    hung_timeout = _expect_int(
        obj.get("hung_window_timeout_ms", 250), "agent.hung_window_timeout_ms", min_val=50, max_val=5000
    )
    dry_run = _expect_bool(obj.get("dry_run", False), "agent.dry_run")

    return AgentConfig(
        poll_interval_ms=poll_interval_ms,
        debounce_samples=debounce_samples,
        debounce_ms=debounce_ms,
        cooldown_ms=cooldown_ms,
        position_tolerance_px=position_tolerance_px,
        missing_window_backoff_ms=missing_backoff,
        missing_window_max_backoff_ms=missing_max_backoff,
        hot_reload=hot_reload,
        reload_check_interval_ms=reload_check_interval_ms,
        restore_on_exit=restore_on_exit,
        pid_file=pid_file,
        stop_file=stop_file,
        skip_when_minimized=skip_when_minimized,
        skip_when_user_dragging=skip_when_user_dragging,
        user_drag_cooldown_ms=user_drag_cooldown_ms,
        hung_window_timeout_ms=hung_timeout,
        dry_run=dry_run,
    )

def _parse_logging(raw: Any, base_dir: Path) -> LoggingConfig:
    if raw is None:
        return LoggingConfig(file=_resolve_path("logs/capture-agent.log", base_dir))
    obj = _expect_dict(raw, "logging")
    _reject_unknown_keys(
        obj,
        {"level", "file", "max_bytes", "backup_count", "json_format", "console"},
        "logging",
    )
    raw_level = _expect_nonempty_str(obj.get("level", "INFO"), "logging.level").upper()
    if raw_level not in _VALID_LOG_LEVELS:
        allowed = ", ".join(sorted(_VALID_LOG_LEVELS))
        raise ConfigError(f"logging.level: invalid value {raw_level!r}; expected one of: {allowed}")
    if "file" in obj:
        raw_file = _expect_optional_nonempty_str(obj["file"], "logging.file")
        log_file = _resolve_path(raw_file, base_dir) if raw_file is not None else None
    else:
        log_file = _resolve_path("logs/capture-agent.log", base_dir)
    max_bytes = _expect_int(
        obj.get("max_bytes", 5 * 1024 * 1024), "logging.max_bytes", min_val=1024, max_val=100 * 1024 * 1024
    )
    backup_count = _expect_int(obj.get("backup_count", 3), "logging.backup_count", min_val=0, max_val=20)
    json_format = _expect_bool(obj.get("json_format", False), "logging.json_format")
    console = _expect_bool(obj.get("console", True), "logging.console")
    return LoggingConfig(
        level=raw_level,  # type: ignore[arg-type]
        file=log_file,
        max_bytes=max_bytes,
        backup_count=backup_count,
        json_format=json_format,
        console=console,
    )


def _parse_monitors(raw: Any) -> dict[str, MonitorSelectorConfig]:
    if raw is None:
        return {"primary": MonitorSelectorConfig(name="primary", selector="primary")}
    obj = _expect_dict(raw, "monitors")
    if not obj:
        raise ConfigError("monitors: must define at least one monitor selector")
    result: dict[str, MonitorSelectorConfig] = {}
    for name, item in obj.items():
        if not name.strip():
            raise ConfigError("monitors: monitor name must not be empty or whitespace-only")
        path = f"monitors.{name}"
        mobj = _expect_dict(item, path)
        _reject_unknown_keys(
            mobj,
            {
                "selector",
                "index",
                "device_name",
                "device_name_regex",
                "width",
                "height",
                "tolerance_px",
                "fallback_to_primary",
            },
            path,
        )
        selector = _expect_enum(mobj.get("selector"), _VALID_MONITOR_SELECTORS, f"{path}.selector")
        fallback_to_primary = _expect_bool(mobj.get("fallback_to_primary", True), f"{path}.fallback_to_primary")

        index: int | None = None
        device_name: str | None = None
        device_name_regex: re.Pattern[str] | None = None
        width: int | None = None
        height: int | None = None
        tolerance_px = 0

        if selector == "index":
            if "index" not in mobj:
                raise ConfigError(f"{path}.index: required when selector='index'")
            index = _expect_int(mobj["index"], f"{path}.index", min_val=0, max_val=64)
            for forbidden in ("device_name", "device_name_regex", "width", "height", "tolerance_px"):
                if forbidden in mobj and mobj[forbidden] is not None:
                    raise ConfigError(f"{path}.{forbidden}: not allowed when selector='index'")
        elif selector == "device_name":
            if "device_name" in mobj and mobj["device_name"] is not None:
                device_name = _expect_nonempty_str(mobj["device_name"], f"{path}.device_name")
            if "device_name_regex" in mobj and mobj["device_name_regex"] is not None:
                device_name_regex = _compile_regex(mobj["device_name_regex"], f"{path}.device_name_regex")
            if device_name is None and device_name_regex is None:
                raise ConfigError(f"{path}: selector='device_name' requires 'device_name' or 'device_name_regex'")
            for forbidden in ("index", "width", "height", "tolerance_px"):
                if forbidden in mobj and mobj[forbidden] is not None:
                    raise ConfigError(f"{path}.{forbidden}: not allowed when selector='device_name'")
        elif selector == "resolution":
            if "width" not in mobj or "height" not in mobj:
                raise ConfigError(f"{path}: selector='resolution' requires both 'width' and 'height'")
            width = _expect_int(mobj["width"], f"{path}.width", min_val=1, max_val=32768)
            height = _expect_int(mobj["height"], f"{path}.height", min_val=1, max_val=32768)
            tolerance_px = _expect_int(mobj.get("tolerance_px", 0), f"{path}.tolerance_px", min_val=0, max_val=500)
            for forbidden in ("index", "device_name", "device_name_regex"):
                if forbidden in mobj and mobj[forbidden] is not None:
                    raise ConfigError(f"{path}.{forbidden}: not allowed when selector='resolution'")
        else:
            # primary or window
            for forbidden in ("index", "device_name", "device_name_regex", "width", "height", "tolerance_px"):
                if forbidden in mobj and mobj[forbidden] is not None:
                    raise ConfigError(f"{path}.{forbidden}: not allowed when selector={selector!r}")

        result[name] = MonitorSelectorConfig(
            name=name,
            selector=selector,  # type: ignore[arg-type]
            index=index,
            device_name=device_name,
            device_name_regex=device_name_regex,
            width=width,
            height=height,
            tolerance_px=tolerance_px,
            fallback_to_primary=fallback_to_primary,
        )
    return result


def _parse_windows(raw: Any) -> dict[str, WindowSelectorConfig]:
    if raw is None:
        raise ConfigError("windows: required section is missing")
    obj = _expect_dict(raw, "windows")
    if not obj:
        raise ConfigError("windows: must define at least a 'primary' window selector")
    if "primary" not in obj:
        raise ConfigError("windows.primary: required target window selector is missing")

    result: dict[str, WindowSelectorConfig] = {}
    for name, item in obj.items():
        if not name.strip():
            raise ConfigError("windows: window selector key must not be empty")
        path = f"windows.{name}"
        wobj = _expect_dict(item, path)
        _reject_unknown_keys(
            wobj,
            {
                "title_contains",
                "title_regex",
                "process_name",
                "class_name",
                "class_regex",
                "exclude_title_regex",
                "visible_only",
                "include_minimized",
                "exclude_cloaked",
                "exclude_tool_windows",
                "exclude_owned_windows",
                "exclude_zero_area",
                "on_multiple",
                "required",
            },
            path,
        )
        title_contains = _expect_optional_nonempty_str(wobj.get("title_contains"), f"{path}.title_contains")
        title_regex = (
            _compile_regex(wobj["title_regex"], f"{path}.title_regex")
            if wobj.get("title_regex") is not None
            else None
        )
        process_name = _expect_optional_nonempty_str(wobj.get("process_name"), f"{path}.process_name")
        class_name = _expect_optional_nonempty_str(wobj.get("class_name"), f"{path}.class_name")
        class_regex = (
            _compile_regex(wobj["class_regex"], f"{path}.class_regex")
            if wobj.get("class_regex") is not None
            else None
        )
        exclude_title_regex = (
            _compile_regex(wobj["exclude_title_regex"], f"{path}.exclude_title_regex")
            if wobj.get("exclude_title_regex") is not None
            else None
        )
        if not any((title_contains, title_regex, process_name, class_name, class_regex)):
            raise ConfigError(
                f"{path}: window selector must specify at least one of "
                "title_contains, title_regex, process_name, class_name, or class_regex"
            )
        visible_only = _expect_bool(wobj.get("visible_only", True), f"{path}.visible_only")
        include_minimized = _expect_bool(wobj.get("include_minimized", True), f"{path}.include_minimized")
        exclude_cloaked = _expect_bool(wobj.get("exclude_cloaked", True), f"{path}.exclude_cloaked")
        exclude_tool_windows = _expect_bool(wobj.get("exclude_tool_windows", True), f"{path}.exclude_tool_windows")
        exclude_owned_windows = _expect_bool(wobj.get("exclude_owned_windows", True), f"{path}.exclude_owned_windows")
        exclude_zero_area = _expect_bool(wobj.get("exclude_zero_area", True), f"{path}.exclude_zero_area")
        on_multiple = _expect_enum(
            wobj.get("on_multiple", "fail_closed"), _VALID_AMBIGUITY_POLICIES, f"{path}.on_multiple"
        )
        default_required = name == "primary"
        required = _expect_bool(wobj.get("required", default_required), f"{path}.required")

        result[name] = WindowSelectorConfig(
            name=name,
            title_contains=title_contains,
            title_regex=title_regex,
            process_name=process_name,
            class_name=class_name,
            class_regex=class_regex,
            exclude_title_regex=exclude_title_regex,
            visible_only=visible_only,
            include_minimized=include_minimized,
            exclude_cloaked=exclude_cloaked,
            exclude_tool_windows=exclude_tool_windows,
            exclude_owned_windows=exclude_owned_windows,
            exclude_zero_area=exclude_zero_area,
            on_multiple=on_multiple,  # type: ignore[arg-type]
            required=required,
        )
    return result


def _parse_replay_events(raw: Any, path: str) -> tuple[ReplayEventConfig, ...]:
    items = _expect_list(raw, path)
    if not items:
        raise ConfigError(f"{path}: replay events list must not be empty")
    events: list[ReplayEventConfig] = []
    for idx, item in enumerate(items):
        epath = f"{path}[{idx}]"
        eobj = _expect_dict(item, epath)
        _reject_unknown_keys(
            eobj,
            {"status", "width", "height", "resolution", "refresh_hz", "detail", "repeat", "delay_ms"},
            epath,
        )
        status = _expect_enum(eobj.get("status", "ok"), _VALID_PROBE_STATUSES, f"{epath}.status")
        width: int | None = None
        height: int | None = None
        if eobj.get("resolution") is not None:
            if eobj.get("width") is not None or eobj.get("height") is not None:
                raise ConfigError(f"{epath}: specify either 'resolution' or 'width'+'height', not both")
            width, height = parse_exact_resolution(eobj["resolution"], f"{epath}.resolution")
        elif eobj.get("width") is not None or eobj.get("height") is not None:
            if eobj.get("width") is None or eobj.get("height") is None:
                raise ConfigError(f"{epath}: both 'width' and 'height' must be specified together")
            width = _expect_int(eobj["width"], f"{epath}.width", min_val=1, max_val=32768)
            height = _expect_int(eobj["height"], f"{epath}.height", min_val=1, max_val=32768)

        if status == "ok" and (width is None or height is None):
            raise ConfigError(f"{epath}: event with status='ok' requires 'width'+'height' or 'resolution'")
        if status != "ok" and (width is not None or height is not None):
            raise ConfigError(f"{epath}: event with status={status!r} must not include resolution dimensions")

        refresh_hz: float | None = None
        if eobj.get("refresh_hz") is not None:
            refresh_hz = _expect_float(
                eobj["refresh_hz"], f"{epath}.refresh_hz", min_val=0.0, strict_min=True, max_val=1000.0
            )
            if status != "ok":
                raise ConfigError(f"{epath}.refresh_hz: only allowed when status='ok'")

        detail = ""
        if "detail" in eobj and eobj["detail"] is not None:
            if not isinstance(eobj["detail"], str):
                raise ConfigError(f"{epath}.detail: expected string")
            detail = eobj["detail"]
        repeat = _expect_int(eobj.get("repeat", 1), f"{epath}.repeat", min_val=1, max_val=1000)
        delay_ms = _expect_int(eobj.get("delay_ms", 0), f"{epath}.delay_ms", min_val=0, max_val=60000)
        events.append(
            ReplayEventConfig(
                status=status,  # type: ignore[arg-type]
                width=width,
                height=height,
                refresh_hz=refresh_hz,
                detail=detail,
                repeat=repeat,
                delay_ms=delay_ms,
            )
        )
    return tuple(events)


def _parse_probe(
    raw: Any,
    path: str,
    base_dir: Path,
    window_names: set[str],
    *,
    depth: int = 0,
) -> ProbeConfig:
    if depth > MAX_CHAIN_DEPTH:
        raise ConfigError(f"{path}: probe chain nesting exceeds maximum depth {MAX_CHAIN_DEPTH}")
    if raw is None:
        raise ConfigError(f"{path}: required probe configuration is missing")
    obj = _expect_dict(raw, path)
    if "type" not in obj:
        raise ConfigError(f"{path}.type: required field is missing")
    ptype = _expect_enum(obj["type"], _VALID_PROBE_TYPES, f"{path}.type")

    if ptype == "json_file":
        _reject_unknown_keys(
            obj,
            {"type", "path", "width_key", "height_key", "refresh_key", "resolution_key", "status_key", "max_age_ms"},
            path,
        )
        raw_p = _expect_nonempty_str(obj.get("path"), f"{path}.path")
        max_age = (
            _expect_int(obj["max_age_ms"], f"{path}.max_age_ms", min_val=1, max_val=86400000)
            if obj.get("max_age_ms") is not None
            else None
        )
        return ProbeConfig(
            type="json_file",
            path=_resolve_path(raw_p, base_dir),
            raw_path=raw_p,
            width_key=_expect_nonempty_str(obj.get("width_key", "width"), f"{path}.width_key"),
            height_key=_expect_nonempty_str(obj.get("height_key", "height"), f"{path}.height_key"),
            refresh_key=_expect_optional_nonempty_str(obj.get("refresh_key", "refresh_hz"), f"{path}.refresh_key"),
            resolution_key=_expect_optional_nonempty_str(
                obj.get("resolution_key", "resolution"), f"{path}.resolution_key"
            ),
            status_key=_expect_optional_nonempty_str(obj.get("status_key", "status"), f"{path}.status_key"),
            max_age_ms=max_age,
        )

    if ptype == "log_tail":
        _reject_unknown_keys(
            obj,
            {"type", "path", "patterns", "no_signal_patterns", "max_bytes", "encoding", "max_age_ms"},
            path,
        )
        raw_p = _expect_nonempty_str(obj.get("path"), f"{path}.path")
        patterns = _compile_regex_list(obj["patterns"], f"{path}.patterns") if "patterns" in obj and obj["patterns"] is not None else ()
        no_sig = (
            _compile_regex_list(obj["no_signal_patterns"], f"{path}.no_signal_patterns")
            if "no_signal_patterns" in obj and obj["no_signal_patterns"] is not None
            else ()
        )
        max_bytes = _expect_int(obj.get("max_bytes", 65536), f"{path}.max_bytes", min_val=256, max_val=10 * 1024 * 1024)
        encoding = _expect_nonempty_str(obj.get("encoding", "utf-8"), f"{path}.encoding")
        max_age = (
            _expect_int(obj["max_age_ms"], f"{path}.max_age_ms", min_val=1, max_val=86400000)
            if obj.get("max_age_ms") is not None
            else None
        )
        return ProbeConfig(
            type="log_tail",
            path=_resolve_path(raw_p, base_dir),
            raw_path=raw_p,
            patterns=patterns,
            no_signal_patterns=no_sig,
            max_bytes=max_bytes,
            encoding=encoding,
            max_age_ms=max_age,
        )

    if ptype == "window_title":
        _reject_unknown_keys(obj, {"type", "window", "patterns", "no_signal_patterns"}, path)
        window = _expect_nonempty_str(obj.get("window", "primary"), f"{path}.window")
        if window not in window_names:
            raise ConfigError(f"{path}.window: references undefined window {window!r}")
        patterns = _compile_regex_list(obj["patterns"], f"{path}.patterns") if "patterns" in obj and obj["patterns"] is not None else ()
        no_sig = (
            _compile_regex_list(obj["no_signal_patterns"], f"{path}.no_signal_patterns")
            if "no_signal_patterns" in obj and obj["no_signal_patterns"] is not None
            else ()
        )
        return ProbeConfig(
            type="window_title",
            window=window,
            patterns=patterns,
            no_signal_patterns=no_sig,
        )

    if ptype == "window_client":
        _reject_unknown_keys(
            obj,
            {
                "type",
                "window",
                "use_visible_rect_fallback",
                "ignore_after_agent_move_ms",
                "self_move_tolerance_px",
                "min_width",
                "min_height",
            },
            path,
        )
        window = _expect_nonempty_str(obj.get("window", "primary"), f"{path}.window")
        if window not in window_names:
            raise ConfigError(f"{path}.window: references undefined window {window!r}")
        return ProbeConfig(
            type="window_client",
            window=window,
            use_visible_rect_fallback=_expect_bool(
                obj.get("use_visible_rect_fallback", True), f"{path}.use_visible_rect_fallback"
            ),
            ignore_after_agent_move_ms=_expect_int(
                obj.get("ignore_after_agent_move_ms", 2500),
                f"{path}.ignore_after_agent_move_ms",
                min_val=0,
                max_val=60000,
            ),
            self_move_tolerance_px=_expect_int(
                obj.get("self_move_tolerance_px", 8), f"{path}.self_move_tolerance_px", min_val=0, max_val=100
            ),
            min_width=_expect_int(obj.get("min_width", 160), f"{path}.min_width", min_val=1, max_val=32768),
            min_height=_expect_int(obj.get("min_height", 90), f"{path}.min_height", min_val=1, max_val=32768),
        )

    if ptype == "command":
        _reject_unknown_keys(
            obj,
            {
                "type",
                "args",
                "timeout_ms",
                "cwd",
                "format",
                "patterns",
                "no_signal_patterns",
                "width_key",
                "height_key",
                "refresh_key",
                "resolution_key",
                "status_key",
            },
            path,
        )
        raw_args = _expect_list(obj.get("args"), f"{path}.args")
        if not raw_args:
            raise ConfigError(f"{path}.args: command args list must not be empty")
        args = tuple(_expect_nonempty_str(a, f"{path}.args[{i}]") for i, a in enumerate(raw_args))
        timeout_ms = _expect_int(obj.get("timeout_ms", 3000), f"{path}.timeout_ms", min_val=100, max_val=60000)
        raw_cwd = _expect_optional_nonempty_str(obj.get("cwd"), f"{path}.cwd")
        cwd = _resolve_path(raw_cwd, base_dir) if raw_cwd is not None else None
        fmt = _expect_enum(obj.get("format", "auto"), _VALID_COMMAND_FORMATS, f"{path}.format")
        patterns = _compile_regex_list(obj["patterns"], f"{path}.patterns") if "patterns" in obj and obj["patterns"] is not None else ()
        no_sig = (
            _compile_regex_list(obj["no_signal_patterns"], f"{path}.no_signal_patterns")
            if "no_signal_patterns" in obj and obj["no_signal_patterns"] is not None
            else ()
        )
        return ProbeConfig(
            type="command",
            args=args,
            timeout_ms=timeout_ms,
            cwd=cwd,
            format=fmt,  # type: ignore[arg-type]
            patterns=patterns,
            no_signal_patterns=no_sig,
            width_key=_expect_nonempty_str(obj.get("width_key", "width"), f"{path}.width_key"),
            height_key=_expect_nonempty_str(obj.get("height_key", "height"), f"{path}.height_key"),
            refresh_key=_expect_optional_nonempty_str(obj.get("refresh_key", "refresh_hz"), f"{path}.refresh_key"),
            resolution_key=_expect_optional_nonempty_str(
                obj.get("resolution_key", "resolution"), f"{path}.resolution_key"
            ),
            status_key=_expect_optional_nonempty_str(obj.get("status_key", "status"), f"{path}.status_key"),
        )

    if ptype == "http_json":
        _reject_unknown_keys(
            obj,
            {"type", "url", "timeout_ms", "headers", "width_key", "height_key", "refresh_key", "resolution_key", "status_key"},
            path,
        )
        url = _expect_nonempty_str(obj.get("url"), f"{path}.url")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ConfigError(f"{path}.url: must start with 'http://' or 'https://'")
        timeout_ms = _expect_int(obj.get("timeout_ms", 2000), f"{path}.timeout_ms", min_val=100, max_val=60000)
        headers_raw = obj.get("headers", {})
        headers_dict = _expect_dict(headers_raw, f"{path}.headers")
        headers: list[tuple[str, str]] = []
        for hk, hv in headers_dict.items():
            headers.append(
                (
                    _expect_nonempty_str(hk, f"{path}.headers"),
                    _expect_nonempty_str(hv, f"{path}.headers.{hk}"),
                )
            )
        return ProbeConfig(
            type="http_json",
            url=url,
            timeout_ms=timeout_ms,
            headers=tuple(headers),
            width_key=_expect_nonempty_str(obj.get("width_key", "width"), f"{path}.width_key"),
            height_key=_expect_nonempty_str(obj.get("height_key", "height"), f"{path}.height_key"),
            refresh_key=_expect_optional_nonempty_str(obj.get("refresh_key", "refresh_hz"), f"{path}.refresh_key"),
            resolution_key=_expect_optional_nonempty_str(
                obj.get("resolution_key", "resolution"), f"{path}.resolution_key"
            ),
            status_key=_expect_optional_nonempty_str(obj.get("status_key", "status"), f"{path}.status_key"),
        )

    if ptype == "replay":
        _reject_unknown_keys(obj, {"type", "path", "events", "loop"}, path)
        has_path = obj.get("path") is not None
        has_events = obj.get("events") is not None
        if has_path == has_events:
            raise ConfigError(f"{path}: replay probe requires exactly one of 'path' or 'events'")
        resolved_path: Path | None = None
        raw_p: str | None = None
        events: tuple[ReplayEventConfig, ...] = ()
        if has_path:
            raw_p = _expect_nonempty_str(obj["path"], f"{path}.path")
            resolved_path = _resolve_path(raw_p, base_dir)
        else:
            events = _parse_replay_events(obj["events"], f"{path}.events")
        loop = _expect_bool(obj.get("loop", False), f"{path}.loop")
        return ProbeConfig(
            type="replay",
            path=resolved_path,
            raw_path=raw_p,
            events=events,
            loop=loop,
        )

    # chain
    _reject_unknown_keys(obj, {"type", "probes", "stop_on_no_signal"}, path)
    sub_raw = _expect_list(obj.get("probes"), f"{path}.probes")
    if not sub_raw:
        raise ConfigError(f"{path}.probes: chain probe must contain at least one child probe")
    children = tuple(
        _parse_probe(child, f"{path}.probes[{i}]", base_dir, window_names, depth=depth + 1)
        for i, child in enumerate(sub_raw)
    )
    stop_on_no_signal = _expect_bool(obj.get("stop_on_no_signal", True), f"{path}.stop_on_no_signal")
    return ProbeConfig(
        type="chain",
        probes=children,
        stop_on_no_signal=stop_on_no_signal,
    )


def _parse_padding(raw: Any, path: str) -> PaddingConfig:
    if raw is None:
        return PaddingConfig()
    if not isinstance(raw, bool) and isinstance(raw, int):
        v = _expect_int(raw, path, min_val=0, max_val=2000)
        return PaddingConfig(left=v, top=v, right=v, bottom=v)
    obj = _expect_dict(raw, path)
    _reject_unknown_keys(obj, {"left", "top", "right", "bottom"}, path)
    return PaddingConfig(
        left=_expect_int(obj.get("left", 0), f"{path}.left", min_val=0, max_val=2000),
        top=_expect_int(obj.get("top", 0), f"{path}.top", min_val=0, max_val=2000),
        right=_expect_int(obj.get("right", 0), f"{path}.right", min_val=0, max_val=2000),
        bottom=_expect_int(obj.get("bottom", 0), f"{path}.bottom", min_val=0, max_val=2000),
    )


def _parse_slots(raw: Any, monitor_names: set[str]) -> dict[str, SlotConfig]:
    if raw is None:
        raise ConfigError("slots: required section is missing")
    obj = _expect_dict(raw, "slots")
    if not obj:
        raise ConfigError("slots: must define at least one slot")

    result: dict[str, SlotConfig] = {}
    for name, item in obj.items():
        if not name.strip():
            raise ConfigError("slots: slot name must not be empty")
        path = f"slots.{name}"
        sobj = _expect_dict(item, path)
        _reject_unknown_keys(
            sobj,
            {
                "monitor",
                "area",
                "units",
                "x",
                "y",
                "width",
                "height",
                "monitor_relative",
                "padding",
                "aspect_mode",
                "align",
                "snap_px",
                "clamp",
                "frame_compensation",
                "topmost",
                "restore_if_maximized",
            },
            path,
        )
        monitor = _expect_nonempty_str(sobj.get("monitor", "primary"), f"{path}.monitor")
        if monitor not in monitor_names:
            raise ConfigError(f"{path}.monitor: references undefined monitor {monitor!r}")
        area = _expect_enum(sobj.get("area", "work_area"), _VALID_DISPLAY_AREAS, f"{path}.area")
        units = _expect_enum(sobj.get("units", "pixels"), _VALID_SLOT_UNITS, f"{path}.units")

        for coord_key in ("x", "y", "width", "height"):
            if coord_key not in sobj:
                raise ConfigError(f"{path}.{coord_key}: required coordinate is missing")

        if units == "pixels":
            x = float(_expect_int(sobj["x"], f"{path}.x", min_val=-65536, max_val=65536))
            y = float(_expect_int(sobj["y"], f"{path}.y", min_val=-65536, max_val=65536))
            width = float(_expect_int(sobj["width"], f"{path}.width", min_val=1, max_val=32768))
            height = float(_expect_int(sobj["height"], f"{path}.height", min_val=1, max_val=32768))
        else:
            x = _expect_float(sobj["x"], f"{path}.x", min_val=0.0, max_val=1.0, strict_max=True)
            y = _expect_float(sobj["y"], f"{path}.y", min_val=0.0, max_val=1.0, strict_max=True)
            width = _expect_float(sobj["width"], f"{path}.width", min_val=0.0, strict_min=True, max_val=1.0)
            height = _expect_float(sobj["height"], f"{path}.height", min_val=0.0, strict_min=True, max_val=1.0)
            if x + width > 1.0 + 1e-6:
                raise ConfigError(f"{path}: normalized x + width ({x + width:.6f}) exceeds 1.0")
            if y + height > 1.0 + 1e-6:
                raise ConfigError(f"{path}: normalized y + height ({y + height:.6f}) exceeds 1.0")

        monitor_relative = _expect_bool(sobj.get("monitor_relative", True), f"{path}.monitor_relative")
        if units == "normalized" and not monitor_relative:
            raise ConfigError(f"{path}.monitor_relative: normalized slots must have monitor_relative=true")

        padding = _parse_padding(sobj.get("padding"), f"{path}.padding")
        if units == "pixels":
            if padding.left + padding.right >= int(width):
                raise ConfigError(
                    f"{path}.padding: horizontal padding ({padding.left + padding.right}) must be < width ({int(width)})"
                )
            if padding.top + padding.bottom >= int(height):
                raise ConfigError(
                    f"{path}.padding: vertical padding ({padding.top + padding.bottom}) must be < height ({int(height)})"
                )

        aspect_mode = _expect_enum(sobj.get("aspect_mode", "fit"), _VALID_ASPECT_MODES, f"{path}.aspect_mode")
        align = _expect_enum(sobj.get("align", "center"), _VALID_ALIGN_MODES, f"{path}.align")
        snap_px = _expect_int(sobj.get("snap_px", 0), f"{path}.snap_px", min_val=0, max_val=200)
        clamp = _expect_enum(sobj.get("clamp", "display"), _VALID_CLAMP_MODES, f"{path}.clamp")
        frame_comp = _expect_enum(
            sobj.get("frame_compensation", "dwm"), _VALID_FRAME_MODES, f"{path}.frame_compensation"
        )
        topmost = _expect_bool(sobj["topmost"], f"{path}.topmost") if sobj.get("topmost") is not None else None
        restore_if_maximized = _expect_bool(sobj.get("restore_if_maximized", True), f"{path}.restore_if_maximized")

        result[name] = SlotConfig(
            name=name,
            monitor=monitor,
            area=area,  # type: ignore[arg-type]
            units=units,  # type: ignore[arg-type]
            x=x,
            y=y,
            width=width,
            height=height,
            monitor_relative=monitor_relative,
            padding=padding,
            aspect_mode=aspect_mode,  # type: ignore[arg-type]
            align=align,  # type: ignore[arg-type]
            snap_px=snap_px,
            clamp=clamp,  # type: ignore[arg-type]
            frame_compensation=frame_comp,  # type: ignore[arg-type]
            topmost=topmost,
            restore_if_maximized=restore_if_maximized,
        )
    return result


def _parse_companions(
    raw: Any,
    path: str,
    window_names: set[str],
    slot_names: set[str],
) -> tuple[CompanionPlacementConfig, ...]:
    if raw is None:
        return ()
    obj = _expect_dict(raw, path)
    placements: list[CompanionPlacementConfig] = []
    for win_name, spec in obj.items():
        cpath = f"{path}.{win_name}"
        if win_name == "primary":
            raise ConfigError(f"{cpath}: 'primary' cannot be listed under companions")
        if win_name not in window_names:
            raise ConfigError(f"{cpath}: references undefined window {win_name!r}")
        if isinstance(spec, str):
            slot = _expect_nonempty_str(spec, cpath)
            if slot not in slot_names:
                raise ConfigError(f"{cpath}: references undefined slot {slot!r}")
            placements.append(CompanionPlacementConfig(window_name=win_name, slot=slot))
        else:
            cobj = _expect_dict(spec, cpath)
            _reject_unknown_keys(cobj, {"slot", "aspect_mode", "align", "topmost", "required"}, cpath)
            slot = _expect_nonempty_str(cobj.get("slot"), f"{cpath}.slot")
            if slot not in slot_names:
                raise ConfigError(f"{cpath}.slot: references undefined slot {slot!r}")
            aspect_mode = (
                _expect_enum(cobj["aspect_mode"], _VALID_ASPECT_MODES, f"{cpath}.aspect_mode")
                if cobj.get("aspect_mode") is not None
                else None
            )
            align = (
                _expect_enum(cobj["align"], _VALID_ALIGN_MODES, f"{cpath}.align")
                if cobj.get("align") is not None
                else None
            )
            topmost = _expect_bool(cobj["topmost"], f"{cpath}.topmost") if cobj.get("topmost") is not None else None
            required = _expect_bool(cobj["required"], f"{cpath}.required") if cobj.get("required") is not None else None
            placements.append(
                CompanionPlacementConfig(
                    window_name=win_name,
                    slot=slot,
                    aspect_mode=aspect_mode,  # type: ignore[arg-type]
                    align=align,  # type: ignore[arg-type]
                    topmost=topmost,
                    required=required,
                )
            )
    return tuple(placements)


def _parse_match(raw: Any, path: str) -> MatchConfig:
    obj = _expect_dict(raw, path)
    _reject_unknown_keys(
        obj,
        {
            "exact",
            "width_min",
            "width_max",
            "height_min",
            "height_max",
            "aspect",
            "aspect_min",
            "aspect_max",
            "aspect_tolerance",
            "refresh_min",
            "refresh_max",
        },
        path,
    )
    exact: tuple[tuple[int, int], ...] = ()
    if obj.get("exact") is not None:
        raw_exact = _expect_list(obj["exact"], f"{path}.exact")
        if not raw_exact:
            raise ConfigError(f"{path}.exact: list must not be empty when specified")
        exact = tuple(parse_exact_resolution(item, f"{path}.exact[{i}]") for i, item in enumerate(raw_exact))

    width_min = (
        _expect_int(obj["width_min"], f"{path}.width_min", min_val=1, max_val=32768)
        if obj.get("width_min") is not None
        else None
    )
    width_max = (
        _expect_int(obj["width_max"], f"{path}.width_max", min_val=1, max_val=32768)
        if obj.get("width_max") is not None
        else None
    )
    if width_min is not None and width_max is not None and width_min > width_max:
        raise ConfigError(f"{path}: width_min ({width_min}) must be <= width_max ({width_max})")

    height_min = (
        _expect_int(obj["height_min"], f"{path}.height_min", min_val=1, max_val=32768)
        if obj.get("height_min") is not None
        else None
    )
    height_max = (
        _expect_int(obj["height_max"], f"{path}.height_max", min_val=1, max_val=32768)
        if obj.get("height_max") is not None
        else None
    )
    if height_min is not None and height_max is not None and height_min > height_max:
        raise ConfigError(f"{path}: height_min ({height_min}) must be <= height_max ({height_max})")

    aspect = parse_aspect_value(obj["aspect"], f"{path}.aspect") if obj.get("aspect") is not None else None
    aspect_min = parse_aspect_value(obj["aspect_min"], f"{path}.aspect_min") if obj.get("aspect_min") is not None else None
    aspect_max = parse_aspect_value(obj["aspect_max"], f"{path}.aspect_max") if obj.get("aspect_max") is not None else None
    if aspect_min is not None and aspect_max is not None and aspect_min > aspect_max:
        raise ConfigError(f"{path}: aspect_min ({aspect_min}) must be <= aspect_max ({aspect_max})")

    aspect_tolerance = _expect_float(
        obj.get("aspect_tolerance", 0.03),
        f"{path}.aspect_tolerance",
        min_val=0.0,
        max_val=1.0,
        strict_max=True,
    )

    refresh_min = (
        _expect_float(obj["refresh_min"], f"{path}.refresh_min", min_val=0.0, strict_min=True, max_val=1000.0)
        if obj.get("refresh_min") is not None
        else None
    )
    refresh_max = (
        _expect_float(obj["refresh_max"], f"{path}.refresh_max", min_val=0.0, strict_min=True, max_val=1000.0)
        if obj.get("refresh_max") is not None
        else None
    )
    if refresh_min is not None and refresh_max is not None and refresh_min > refresh_max:
        raise ConfigError(f"{path}: refresh_min ({refresh_min}) must be <= refresh_max ({refresh_max})")

    has_criterion = any(
        [
            bool(exact),
            width_min is not None,
            width_max is not None,
            height_min is not None,
            height_max is not None,
            aspect is not None,
            aspect_min is not None,
            aspect_max is not None,
            refresh_min is not None,
            refresh_max is not None,
        ]
    )
    if not has_criterion:
        raise ConfigError(
            f"{path}: non-fallback match block must specify at least one resolution, aspect, or refresh criterion"
        )

    return MatchConfig(
        exact=exact,
        width_min=width_min,
        width_max=width_max,
        height_min=height_min,
        height_max=height_max,
        aspect=aspect,
        aspect_min=aspect_min,
        aspect_max=aspect_max,
        aspect_tolerance=aspect_tolerance,
        refresh_min=refresh_min,
        refresh_max=refresh_max,
    )


def _parse_rules(
    raw: Any,
    slot_names: set[str],
    window_names: set[str],
) -> tuple[RuleConfig, ...]:
    if raw is None:
        raise ConfigError("rules: required section is missing")
    items = _expect_list(raw, "rules")
    if not items:
        raise ConfigError("rules: must define at least one layout rule")

    rules: list[RuleConfig] = []
    seen_names: set[str] = set()
    enabled_fallbacks = 0

    for idx, item in enumerate(items):
        path = f"rules[{idx}]"
        robj = _expect_dict(item, path)
        _reject_unknown_keys(
            robj,
            {"name", "enabled", "priority", "fallback", "match", "slot", "aspect_mode", "align", "topmost", "companions"},
            path,
        )
        name = _expect_nonempty_str(robj.get("name"), f"{path}.name")
        if name in seen_names:
            raise ConfigError(f"{path}.name: duplicate rule name {name!r}")
        seen_names.add(name)

        enabled = _expect_bool(robj.get("enabled", True), f"{path}.enabled")
        priority = _expect_int(robj.get("priority", 100), f"{path}.priority", min_val=-100000, max_val=100000)
        fallback = _expect_bool(robj.get("fallback", False), f"{path}.fallback")

        slot = _expect_nonempty_str(robj.get("slot"), f"{path}.slot")
        if slot not in slot_names:
            raise ConfigError(f"{path}.slot: references undefined slot {slot!r}")

        match_cfg: MatchConfig | None = None
        if fallback:
            if robj.get("match") is not None:
                raise ConfigError(f"{path}.match: fallback rule must not specify a 'match' block")
            if enabled:
                enabled_fallbacks += 1
                if enabled_fallbacks > 1:
                    raise ConfigError(f"{path}: at most one enabled fallback rule is allowed")
        else:
            if robj.get("match") is None:
                raise ConfigError(f"{path}.match: required for non-fallback rule {name!r}")
            match_cfg = _parse_match(robj["match"], f"{path}.match")

        aspect_mode = (
            _expect_enum(robj["aspect_mode"], _VALID_ASPECT_MODES, f"{path}.aspect_mode")
            if robj.get("aspect_mode") is not None
            else None
        )
        align = (
            _expect_enum(robj["align"], _VALID_ALIGN_MODES, f"{path}.align")
            if robj.get("align") is not None
            else None
        )
        topmost = _expect_bool(robj["topmost"], f"{path}.topmost") if robj.get("topmost") is not None else None
        companions = _parse_companions(robj.get("companions"), f"{path}.companions", window_names, slot_names)

        rules.append(
            RuleConfig(
                name=name,
                slot=slot,
                enabled=enabled,
                priority=priority,
                fallback=fallback,
                match=match_cfg,
                aspect_mode=aspect_mode,  # type: ignore[arg-type]
                align=align,  # type: ignore[arg-type]
                topmost=topmost,
                companions=companions,
            )
        )

    return tuple(rules)


def _parse_signal_lost(
    raw: Any,
    slot_names: set[str],
    window_names: set[str],
) -> SignalLostConfig:
    if raw is None:
        return SignalLostConfig()
    obj = _expect_dict(raw, "signal_lost")
    _reject_unknown_keys(
        obj,
        {"action", "slot", "companions", "debounce_samples", "debounce_ms"},
        "signal_lost",
    )
    action = _expect_enum(obj.get("action", "hold"), _VALID_SIGNAL_LOST_ACTIONS, "signal_lost.action")
    slot = _expect_optional_nonempty_str(obj.get("slot"), "signal_lost.slot")
    companions = _parse_companions(obj.get("companions"), "signal_lost.companions", window_names, slot_names)
    if action == "move_to_slot":
        if slot is None:
            raise ConfigError("signal_lost.slot: required when signal_lost.action='move_to_slot'")
        if slot not in slot_names:
            raise ConfigError(f"signal_lost.slot: references undefined slot {slot!r}")
    else:
        if slot is not None:
            raise ConfigError("signal_lost.slot: must not be set when signal_lost.action='hold'")
        if companions:
            raise ConfigError("signal_lost.companions: only allowed when signal_lost.action='move_to_slot'")

    debounce_samples = _expect_int(
        obj.get("debounce_samples", 3), "signal_lost.debounce_samples", min_val=1, max_val=50
    )
    debounce_ms = _expect_int(obj.get("debounce_ms", 2000), "signal_lost.debounce_ms", min_val=0, max_val=120000)
    return SignalLostConfig(
        action=action,  # type: ignore[arg-type]
        slot=slot,
        companions=companions,
        debounce_samples=debounce_samples,
        debounce_ms=debounce_ms,
    )


def _parse_rect(raw: Any, path: str) -> Rect:
    obj = _expect_dict(raw, path)
    _reject_unknown_keys(obj, {"x", "y", "width", "height"}, path)
    for k in ("x", "y", "width", "height"):
        if k not in obj:
            raise ConfigError(f"{path}.{k}: required rect field missing")
    return Rect(
        x=_expect_int(obj["x"], f"{path}.x", min_val=-65536, max_val=65536),
        y=_expect_int(obj["y"], f"{path}.y", min_val=-65536, max_val=65536),
        width=_expect_int(obj["width"], f"{path}.width", min_val=1, max_val=32768),
        height=_expect_int(obj["height"], f"{path}.height", min_val=1, max_val=32768),
    )


def _parse_margins(raw: Any, path: str) -> FrameMargins:
    if raw is None:
        return FrameMargins()
    obj = _expect_dict(raw, path)
    _reject_unknown_keys(obj, {"left", "top", "right", "bottom"}, path)
    return FrameMargins(
        left=_expect_int(obj.get("left", 0), f"{path}.left", min_val=0, max_val=500),
        top=_expect_int(obj.get("top", 0), f"{path}.top", min_val=0, max_val=500),
        right=_expect_int(obj.get("right", 0), f"{path}.right", min_val=0, max_val=500),
        bottom=_expect_int(obj.get("bottom", 0), f"{path}.bottom", min_val=0, max_val=500),
    )

def _parse_capture_device(raw: Any) -> CaptureDeviceConfig:
    if raw is None:
        return CaptureDeviceConfig()
    obj = _expect_dict(raw, "capture_device")
    _reject_unknown_keys(
        obj,
        {"enabled", "friendly_name_patterns", "exclude_name_patterns", "warn_if_absent"},
        "capture_device",
    )
    enabled = _expect_bool(obj.get("enabled", True), "capture_device.enabled")
    if "friendly_name_patterns" in obj and obj["friendly_name_patterns"] is not None:
        include_pats = _compile_regex_list(obj["friendly_name_patterns"], "capture_device.friendly_name_patterns")
    else:
        include_pats = tuple(re.compile(p, re.IGNORECASE) for p in DEFAULT_CAPTURE_INCLUDE_PATTERNS)
    if "exclude_name_patterns" in obj and obj["exclude_name_patterns"] is not None:
        exclude_pats = _compile_regex_list(obj["exclude_name_patterns"], "capture_device.exclude_name_patterns")
    else:
        exclude_pats = tuple(re.compile(p, re.IGNORECASE) for p in DEFAULT_CAPTURE_EXCLUDE_PATTERNS)
    warn_if_absent = _expect_bool(obj.get("warn_if_absent", True), "capture_device.warn_if_absent")
    return CaptureDeviceConfig(
        enabled=enabled,
        friendly_name_patterns=include_pats,
        exclude_name_patterns=exclude_pats,
        warn_if_absent=warn_if_absent,
    )


def _parse_simulation(raw: Any) -> SimulationConfig | None:
    if raw is None:
        return None
    obj = _expect_dict(raw, "simulation")
    _reject_unknown_keys(
        obj,
        {"monitors", "windows", "capture_devices", "max_ticks", "tick_step_ms"},
        "simulation",
    )
    raw_monitors = _expect_list(obj.get("monitors"), "simulation.monitors")
    if not raw_monitors:
        raise ConfigError("simulation.monitors: must define at least one simulated monitor")
    monitors: list[MonitorInfo] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_monitors):
        mpath = f"simulation.monitors[{idx}]"
        mobj = _expect_dict(item, mpath)
        _reject_unknown_keys(
            mobj,
            {"id", "index", "primary", "bounds", "work_area", "dpi", "friendly_name"},
            mpath,
        )
        mid = _expect_nonempty_str(mobj.get("id"), f"{mpath}.id")
        if mid in seen_ids:
            raise ConfigError(f"{mpath}.id: duplicate monitor id {mid!r}")
        seen_ids.add(mid)
        mindex = _expect_int(mobj.get("index", idx), f"{mpath}.index", min_val=0, max_val=64)
        primary = _expect_bool(mobj.get("primary", idx == 0), f"{mpath}.primary")
        bounds = _parse_rect(mobj.get("bounds"), f"{mpath}.bounds")
        work_area = _parse_rect(mobj["work_area"], f"{mpath}.work_area") if mobj.get("work_area") is not None else bounds
        dpi = _expect_int(mobj["dpi"], f"{mpath}.dpi", min_val=48, max_val=960) if mobj.get("dpi") is not None else None
        friendly = ""
        if mobj.get("friendly_name") is not None:
            if not isinstance(mobj["friendly_name"], str):
                raise ConfigError(f"{mpath}.friendly_name: expected string")
            friendly = mobj["friendly_name"]
        monitors.append(
            MonitorInfo(
                id=mid,
                index=mindex,
                primary=primary,
                bounds=bounds,
                work_area=work_area,
                dpi=dpi,
                friendly_name=friendly,
            )
        )

    raw_windows = _expect_list(obj.get("windows", []), "simulation.windows")
    windows: list[WindowInfo] = []
    seen_hwnds: set[int] = set()
    for idx, item in enumerate(raw_windows):
        wpath = f"simulation.windows[{idx}]"
        wobj = _expect_dict(item, wpath)
        _reject_unknown_keys(
            wobj,
            {
                "hwnd",
                "title",
                "class_name",
                "process_name",
                "pid",
                "rect",
                "visible_rect",
                "client_rect",
                "frame_margins",
                "client_margins",
                "is_minimized",
                "is_maximized",
                "is_visible",
                "is_user_dragging",
                "topmost",
                "is_hung",
                "is_cloaked",
                "is_tool_window",
                "is_owned",
                "normal_rect",
                "process_create_time",
                "dpi",
            },
            wpath,
        )
        hwnd = _expect_int(wobj.get("hwnd", 1000 + idx), f"{wpath}.hwnd", min_val=1)
        if hwnd in seen_hwnds:
            raise ConfigError(f"{wpath}.hwnd: duplicate hwnd {hwnd}")
        seen_hwnds.add(hwnd)
        title = wobj.get("title", "")
        if not isinstance(title, str):
            raise ConfigError(f"{wpath}.title: expected string")
        class_name = wobj.get("class_name", "")
        if not isinstance(class_name, str):
            raise ConfigError(f"{wpath}.class_name: expected string")
        process_name = wobj.get("process_name", "")
        if not isinstance(process_name, str):
            raise ConfigError(f"{wpath}.process_name: expected string")
        pid = _expect_int(wobj.get("pid", 5000 + idx), f"{wpath}.pid", min_val=1)
        rect = _parse_rect(wobj.get("rect"), f"{wpath}.rect")
        frame_margins = _parse_margins(wobj.get("frame_margins"), f"{wpath}.frame_margins")
        client_margins = _parse_margins(wobj.get("client_margins"), f"{wpath}.client_margins")
        visible_rect = (
            _parse_rect(wobj["visible_rect"], f"{wpath}.visible_rect")
            if wobj.get("visible_rect") is not None
            else frame_margins.shrink(rect)
        )
        client_rect = (
            _parse_rect(wobj["client_rect"], f"{wpath}.client_rect")
            if wobj.get("client_rect") is not None
            else client_margins.shrink(rect)
        )
        normal_rect = (
            _parse_rect(wobj["normal_rect"], f"{wpath}.normal_rect")
            if wobj.get("normal_rect") is not None
            else None
        )
        process_create_time = (
            _expect_int(wobj["process_create_time"], f"{wpath}.process_create_time", min_val=0)
            if wobj.get("process_create_time") is not None
            else None
        )
        dpi = _expect_int(wobj["dpi"], f"{wpath}.dpi", min_val=48, max_val=960) if wobj.get("dpi") is not None else None
        windows.append(
            WindowInfo(
                hwnd=hwnd,
                title=title,
                class_name=class_name,
                process_name=process_name,
                pid=pid,
                rect=rect,
                visible_rect=visible_rect,
                client_rect=client_rect,
                frame_margins=frame_margins,
                client_margins=client_margins,
                is_minimized=_expect_bool(wobj.get("is_minimized", False), f"{wpath}.is_minimized"),
                is_maximized=_expect_bool(wobj.get("is_maximized", False), f"{wpath}.is_maximized"),
                is_visible=_expect_bool(wobj.get("is_visible", True), f"{wpath}.is_visible"),
                is_user_dragging=_expect_bool(wobj.get("is_user_dragging", False), f"{wpath}.is_user_dragging"),
                topmost=_expect_bool(wobj.get("topmost", False), f"{wpath}.topmost"),
                is_hung=_expect_bool(wobj.get("is_hung", False), f"{wpath}.is_hung"),
                is_cloaked=_expect_bool(wobj.get("is_cloaked", False), f"{wpath}.is_cloaked"),
                is_tool_window=_expect_bool(wobj.get("is_tool_window", False), f"{wpath}.is_tool_window"),
                is_owned=_expect_bool(wobj.get("is_owned", False), f"{wpath}.is_owned"),
                normal_rect=normal_rect,
                process_create_time=process_create_time,
                dpi=dpi,
            )
        )
    raw_devs = _expect_list(obj.get("capture_devices", []), "simulation.capture_devices")
    capture_devices: list[CaptureDeviceInfo] = []
    for idx, item in enumerate(raw_devs):
        dpath = f"simulation.capture_devices[{idx}]"
        if isinstance(item, str):
            fname = _expect_nonempty_str(item, dpath)
            capture_devices.append(CaptureDeviceInfo(friendly_name=fname, source="simulated", present=True))
        else:
            dobj = _expect_dict(item, dpath)
            _reject_unknown_keys(dobj, {"friendly_name", "source", "device_path", "present"}, dpath)
            fname = _expect_nonempty_str(dobj.get("friendly_name"), f"{dpath}.friendly_name")
            src = _expect_nonempty_str(dobj.get("source", "simulated"), f"{dpath}.source")
            dev_path = dobj.get("device_path", "")
            if not isinstance(dev_path, str):
                raise ConfigError(f"{dpath}.device_path: expected string")
            present = _expect_bool(dobj.get("present", True), f"{dpath}.present")
            capture_devices.append(
                CaptureDeviceInfo(
                    friendly_name=fname,
                    source=src,
                    device_path=dev_path,
                    present=present,
                )
            )

    max_ticks = (
        _expect_int(obj["max_ticks"], "simulation.max_ticks", min_val=1, max_val=100000)
        if obj.get("max_ticks") is not None
        else None
    )
    tick_step_ms = (
        _expect_int(obj["tick_step_ms"], "simulation.tick_step_ms", min_val=0, max_val=60000)
        if obj.get("tick_step_ms") is not None
        else None
    )
    return SimulationConfig(
        monitors=tuple(monitors),
        windows=tuple(windows),
        capture_devices=tuple(capture_devices),
        max_ticks=max_ticks,
        tick_step_ms=tick_step_ms,
    )


def parse_config_dict(
    raw: Any,
    *,
    base_dir: Path | None = None,
    config_path: Path | None = None,
) -> AppConfig:
    """Validate a decoded JSON dictionary and return an immutable AppConfig."""
    root = _expect_dict(raw, "<root>")
    _reject_unknown_keys(
        root,
        {
            "schema_version",
            "agent",
            "logging",
            "monitors",
            "windows",
            "probe",
            "slots",
            "rules",
            "signal_lost",
            "capture_device",
            "simulation",
        },
        "<root>",
    )
    resolved_base = (base_dir if base_dir is not None else (config_path.parent if config_path else Path.cwd())).resolve()

    schema_version = _expect_int(root.get("schema_version", 1), "schema_version", min_val=1, max_val=1)
    agent = _parse_agent(root.get("agent"), resolved_base)
    logging_cfg = _parse_logging(root.get("logging"), resolved_base)
    monitors = _parse_monitors(root.get("monitors"))
    windows = _parse_windows(root.get("windows"))
    probe = _parse_probe(root.get("probe"), "probe", resolved_base, set(windows.keys()))
    slots = _parse_slots(root.get("slots"), set(monitors.keys()))
    rules = _parse_rules(root.get("rules"), set(slots.keys()), set(windows.keys()))
    signal_lost = _parse_signal_lost(root.get("signal_lost"), set(slots.keys()), set(windows.keys()))
    capture_device = _parse_capture_device(root.get("capture_device"))
    simulation = _parse_simulation(root.get("simulation"))

    return AppConfig(
        schema_version=schema_version,
        agent=agent,
        logging=logging_cfg,
        monitors=monitors,
        windows=windows,
        probe=probe,
        slots=slots,
        rules=rules,
        signal_lost=signal_lost,
        capture_device=capture_device,
        simulation=simulation,
        config_path=config_path.resolve() if config_path is not None else None,
        base_dir=resolved_base,
    )


def load_config(path: str | Path) -> AppConfig:
    """Load and strictly validate a JSON configuration file."""
    cfg_path = Path(path).resolve()
    try:
        raw_text = cfg_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"Unable to read config file {cfg_path}: {exc}") from exc
    data = loads_strict_json(raw_text, source_label=str(cfg_path))
    return parse_config_dict(data, base_dir=cfg_path.parent, config_path=cfg_path)


def load_replay_events_file(path: Path) -> tuple[ReplayEventConfig, ...]:
    """Load and validate a standalone replay events JSON file (array or {'events': [...] })."""
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"Unable to read replay file {path}: {exc}") from exc
    data = loads_strict_json(raw_text, source_label=str(path))
    if isinstance(data, list):
        return _parse_replay_events(data, f"{path}")
    if isinstance(data, dict):
        _reject_unknown_keys(data, {"events"}, str(path))
        if "events" not in data:
            raise ConfigError(f"{path}: replay object must contain 'events'")
        return _parse_replay_events(data["events"], f"{path}.events")
    raise ConfigError(f"{path}: replay file must contain a JSON array or {{\"events\": [...]}}")
