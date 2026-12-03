"""Pluggable resolution probes with uniform ProbeReading contract and feedback-loop protection."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import glob
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.request

from .config import ProbeConfig, ReplayEventConfig, load_replay_events_file
from .models import ProbeReading, ProbeStatus, Rect, Resolution, WindowInfo

_DEFAULT_RESOLUTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bwidth\s*[=:]\s*(?P<width>\d{3,5})\b.*?\bheight\s*[=:]\s*(?P<height>\d{3,5})\b"
        r"(?:.*?(?:refresh(?:_hz)?|fps|rate)\s*[=:]\s*(?P<refresh>\d{2,3}(?:\.\d{1,3})?))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!\d)(?P<width>\d{3,5})\s*[xX×]\s*(?P<height>\d{3,5})"
        r"(?:(?P<scan>[piPI])(?P<refresh_scan>\d{2,3}(?:\.\d{1,3})?)?(?=\s|$|[^a-zA-Z0-9]))?"
        r"(?:\s*(?:@\s*|at\s+|/\s*|,\s*|-\s*|\(\s*)?(?P<refresh_unit>\d{2,3}(?:\.\d{1,3})?)\s*(?:hz|fps)\b"
        r"|\s*@\s*(?P<refresh_at>\d{2,3}(?:\.\d{1,3})?)\b)?",
        re.IGNORECASE,
    ),
)

_DEFAULT_NO_SIGNAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:no\s*signal|signal\s*lost|no\s*video\s*input|no\s*input|input\s*lost|video\s*lost)\b",
        re.IGNORECASE,
    ),
)

_REFRESH_STR_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:hz|fps)?\s*$", re.IGNORECASE)

_NO_SIGNAL_STATUS_VALUES = {
    "no_signal",
    "no signal",
    "nosignal",
    "signal_lost",
    "signal lost",
    "lost",
    "disconnected",
    "no_input",
    "no input",
    "offline",
}
_UNAVAILABLE_STATUS_VALUES = {"unavailable", "unknown", "idle", "waiting", "pending"}
_ERROR_STATUS_VALUES = {"error", "failed", "fault"}
_OK_STATUS_VALUES = {"ok", "locked", "active", "connected", "signal", "streaming", "online"}


@dataclass(frozen=True)
class ProbeContext:
    """Snapshot passed to probes on each poll cycle."""

    now: float
    wall_time: float
    windows: dict[str, WindowInfo | None] = field(default_factory=dict)


def _safe_resolution(width: int, height: int, refresh_hz: float | None = None) -> Resolution | None:
    if isinstance(width, bool) or isinstance(height, bool):
        return None
    if width < 64 or height < 64 or width > 32768 or height > 32768:
        return None
    clean_refresh: float | None = None
    if refresh_hz is not None:
        if isinstance(refresh_hz, bool) or not math.isfinite(refresh_hz) or refresh_hz <= 0 or refresh_hz > 1000.0:
            clean_refresh = None
        else:
            clean_refresh = float(refresh_hz)
    return Resolution(width=int(width), height=int(height), refresh_hz=clean_refresh)


def _parse_refresh_value(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        fval = float(raw)
        return fval if math.isfinite(fval) and 0 < fval <= 1000.0 else None
    if isinstance(raw, str):
        m = _REFRESH_STR_RE.match(raw)
        if m:
            fval = float(m.group(1))
            return fval if math.isfinite(fval) and 0 < fval <= 1000.0 else None
    return None


def _extract_from_regex_match(match: re.Match[str]) -> Resolution | None:
    gd = match.groupdict()
    raw_w = gd.get("width")
    raw_h = gd.get("height")
    raw_r = gd.get("refresh") or gd.get("refresh_unit") or gd.get("refresh_at") or gd.get("refresh_scan")

    if raw_w is None or raw_h is None:
        groups = match.groups()
        if len(groups) < 2:
            return None
        raw_w, raw_h = groups[0], groups[1]
        if raw_r is None and len(groups) >= 3 and groups[2] is not None:
            raw_r = groups[2]

    try:
        w = int(str(raw_w))
        h = int(str(raw_h))
    except (TypeError, ValueError):
        return None
    refresh = _parse_refresh_value(raw_r)
    return _safe_resolution(w, h, refresh)


def parse_resolution_text(
    text: str,
    *,
    patterns: tuple[re.Pattern[str], ...] = (),
    no_signal_patterns: tuple[re.Pattern[str], ...] = (),
    use_default_no_signal: bool = True,
) -> tuple[ProbeStatus, Resolution | None, str]:
    """Parse resolution or no-signal status from free-form text (single line or string)."""
    if not text:
        return ("unavailable", None, "empty text")

    ns_patterns = no_signal_patterns if no_signal_patterns else (_DEFAULT_NO_SIGNAL_PATTERNS if use_default_no_signal else ())
    for pat in ns_patterns:
        if pat.search(text):
            return ("no_signal", None, f"matched no-signal pattern {pat.pattern!r}")

    res_patterns = patterns if patterns else _DEFAULT_RESOLUTION_PATTERNS
    for pat in res_patterns:
        m = pat.search(text)
        if m:
            res = _extract_from_regex_match(m)
            if res is not None:
                return ("ok", res, f"parsed {res.label}")

    return ("unavailable", None, "no resolution match")


def _lookup_dot_path(data: Any, key_path: str | None) -> Any:
    if key_path is None or not isinstance(data, dict):
        return None
    if key_path in data:
        return data[key_path]
    cur: Any = data
    for part in key_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def parse_resolution_mapping(
    data: Any,
    *,
    width_key: str = "width",
    height_key: str = "height",
    refresh_key: str | None = "refresh_hz",
    resolution_key: str | None = "resolution",
    status_key: str | None = "status",
) -> tuple[ProbeStatus, Resolution | None, str]:
    """Extract a ProbeStatus and optional Resolution from a decoded JSON mapping."""
    if not isinstance(data, dict):
        return ("error", None, f"expected JSON object, got {type(data).__name__}")

    if status_key is not None:
        raw_status = _lookup_dot_path(data, status_key)
        if isinstance(raw_status, bool):
            if not raw_status:
                return ("no_signal", None, f"{status_key}=false")
        elif isinstance(raw_status, str):
            norm = raw_status.strip().casefold()
            if norm in _NO_SIGNAL_STATUS_VALUES:
                return ("no_signal", None, f"{status_key}={raw_status!r}")
            if norm in _UNAVAILABLE_STATUS_VALUES:
                return ("unavailable", None, f"{status_key}={raw_status!r}")
            if norm in _ERROR_STATUS_VALUES:
                return ("error", None, f"{status_key}={raw_status!r}")
            if norm and norm not in _OK_STATUS_VALUES:
                return ("unavailable", None, f"unrecognized {status_key}={raw_status!r}")

    refresh_val = _parse_refresh_value(_lookup_dot_path(data, refresh_key)) if refresh_key else None

    raw_w = _lookup_dot_path(data, width_key)
    raw_h = _lookup_dot_path(data, height_key)
    if raw_w is not None and raw_h is not None:
        if not isinstance(raw_w, bool) and not isinstance(raw_h, bool):
            try:
                w = int(raw_w)
                h = int(raw_h)
            except (TypeError, ValueError):
                return ("error", None, f"invalid width/height values: {raw_w!r}x{raw_h!r}")
            if w == 0 and h == 0:
                return ("no_signal", None, "zero resolution (0x0)")
            res = _safe_resolution(w, h, refresh_val)
            if res is not None:
                return ("ok", res, f"json fields {res.label}")
            return ("error", None, f"out-of-range resolution: {w}x{h}")

    if resolution_key is not None:
        raw_res = _lookup_dot_path(data, resolution_key)
        if isinstance(raw_res, str):
            st, res, detail = parse_resolution_text(raw_res)
            if st == "ok" and res is not None:
                if refresh_val is not None and res.refresh_hz is None:
                    res = Resolution(res.width, res.height, refresh_val)
                return ("ok", res, detail)
            if st == "no_signal":
                return ("no_signal", None, detail)
        elif isinstance(raw_res, list) and len(raw_res) == 2:
            if not isinstance(raw_res[0], bool) and not isinstance(raw_res[1], bool):
                try:
                    w, h = int(raw_res[0]), int(raw_res[1])
                except (TypeError, ValueError):
                    return ("error", None, f"invalid resolution list: {raw_res!r}")
                if w == 0 and h == 0:
                    return ("no_signal", None, "zero resolution [0, 0]")
                res = _safe_resolution(w, h, refresh_val)
                if res is not None:
                    return ("ok", res, f"json resolution list {res.label}")
        elif isinstance(raw_res, dict):
            return parse_resolution_mapping(
                raw_res,
                width_key="width",
                height_key="height",
                refresh_key="refresh_hz",
                resolution_key=None,
                status_key="status",
            )

    return ("unavailable", None, "resolution fields absent")


class ResolutionProbe(ABC):
    """Uniform interface for resolution probes."""

    def __init__(self, source_name: str) -> None:
        self.source_name = source_name

    @abstractmethod
    def poll(self, ctx: ProbeContext) -> ProbeReading:
        """Perform one non-blocking / bounded-timeout poll."""

    def notify_agent_move(
        self,
        target_name: str,
        expected_client_rect: Rect,
        applied_resolution: Resolution | None,
        now: float,
    ) -> None:
        """Notify probe that the agent intentionally moved/resized target_name."""

    def reset(self) -> None:
        """Reset any internal probe state (e.g., on config reload)."""

    def is_exhausted(self) -> bool:
        """Return True if a finite replay probe has consumed all events."""
        return False


class JsonFileProbe(ResolutionProbe):
    """Reads resolution telemetry from a JSON file written by a capture app or helper."""

    def __init__(self, config: ProbeConfig) -> None:
        assert config.path is not None
        super().__init__(f"json_file:{config.path.name}")
        self.config = config
        self.path = config.path

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return ProbeReading("unavailable", None, self.source_name, f"file not found: {self.path}", ctx.now)
        except OSError as exc:
            return ProbeReading("error", None, self.source_name, f"stat failed: {exc}", ctx.now)

        if self.config.max_age_ms is not None:
            age_ms = (ctx.wall_time - st.st_mtime) * 1000.0
            if age_ms > self.config.max_age_ms:
                return ProbeReading(
                    "unavailable",
                    None,
                    self.source_name,
                    f"stale file (age {int(age_ms)}ms > {self.config.max_age_ms}ms)",
                    ctx.now,
                )

        try:
            raw = self.path.read_text(encoding="utf-8-sig")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            return ProbeReading("error", None, self.source_name, f"read/parse error: {exc}", ctx.now)

        status, res, detail = parse_resolution_mapping(
            data,
            width_key=self.config.width_key,
            height_key=self.config.height_key,
            refresh_key=self.config.refresh_key,
            resolution_key=self.config.resolution_key,
            status_key=self.config.status_key,
        )
        return ProbeReading(status, res, self.source_name, detail, ctx.now)


class LogTailProbe(ResolutionProbe):
    """Tails a capture-application log file (supporting globs and log rotation)."""

    def __init__(self, config: ProbeConfig) -> None:
        assert config.path is not None
        super().__init__(f"log_tail:{config.raw_path or config.path.name}")
        self.config = config
        self._path_pattern = str(config.path)
        self._tracked_path: Path | None = None
        self._tracked_id: tuple[int, int] | None = None
        self._offset: int = 0
        self._last_reading: ProbeReading | None = None
        self._last_match_wall_time: float | None = None

    def reset(self) -> None:
        self._tracked_path = None
        self._tracked_id = None
        self._offset = 0
        self._last_reading = None
        self._last_match_wall_time = None

    def _resolve_latest_file(self) -> Path | None:
        if any(ch in self._path_pattern for ch in "*?[]"):
            matches = [Path(p) for p in glob.glob(self._path_pattern) if Path(p).is_file()]
            if not matches:
                return None
            matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return matches[0]
        p = Path(self._path_pattern)
        return p if p.is_file() else None

    def _read_window_text(self, path: Path, start_offset: int, file_size: int) -> tuple[str, int]:
        max_bytes = self.config.max_bytes
        if start_offset == 0 and file_size > max_bytes:
            read_from = file_size - max_bytes
        elif file_size - start_offset > max_bytes:
            read_from = file_size - max_bytes
        else:
            read_from = start_offset

        with path.open("rb") as fh:
            fh.seek(read_from)
            chunk = fh.read(max_bytes)
            new_offset = fh.tell()
        return chunk.decode(self.config.encoding, errors="replace"), new_offset

    def _scan_lines(self, text: str) -> tuple[ProbeStatus, Resolution | None, str] | None:
        lines = text.splitlines()
        for line in reversed(lines):
            stripped = line.strip()
            if not stripped:
                continue
            status, res, detail = parse_resolution_text(
                stripped,
                patterns=self.config.patterns,
                no_signal_patterns=self.config.no_signal_patterns,
            )
            if status in ("ok", "no_signal"):
                return (status, res, detail)
        return None

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        try:
            target = self._resolve_latest_file()
        except OSError as exc:
            return ProbeReading("error", None, self.source_name, f"glob error: {exc}", ctx.now)

        if target is None:
            return ProbeReading("unavailable", None, self.source_name, "no matching log file", ctx.now)

        try:
            st = target.stat()
        except OSError as exc:
            return ProbeReading("error", None, self.source_name, f"stat failed: {exc}", ctx.now)

        if self.config.max_age_ms is not None:
            age_ms = (ctx.wall_time - st.st_mtime) * 1000.0
            if age_ms > self.config.max_age_ms:
                return ProbeReading(
                    "unavailable",
                    None,
                    self.source_name,
                    f"stale log file (age {int(age_ms)}ms > {self.config.max_age_ms}ms)",
                    ctx.now,
                )

        file_id = (getattr(st, "st_dev", 0), getattr(st, "st_ino", 0))
        rotated = (
            self._tracked_path != target
            or (self._tracked_id is not None and file_id != (0, 0) and self._tracked_id != file_id)
            or st.st_size < self._offset
        )
        if rotated:
            self._tracked_path = target
            self._tracked_id = file_id
            self._offset = 0

        if st.st_size == self._offset and self._last_reading is not None:
            return ProbeReading(
                self._last_reading.status,
                self._last_reading.resolution,
                self.source_name,
                f"{self._last_reading.detail} (cached)",
                ctx.now,
            )

        try:
            text, new_offset = self._read_window_text(target, self._offset, st.st_size)
        except OSError as exc:
            return ProbeReading("error", None, self.source_name, f"read error: {exc}", ctx.now)

        self._offset = new_offset
        found = self._scan_lines(text)
        if found is not None:
            status, res, detail = found
            reading = ProbeReading(status, res, self.source_name, f"{target.name}: {detail}", ctx.now)
            self._last_reading = reading
            self._last_match_wall_time = ctx.wall_time
            return reading

        if self._last_reading is not None:
            return ProbeReading(
                self._last_reading.status,
                self._last_reading.resolution,
                self.source_name,
                f"{self._last_reading.detail} (unchanged)",
                ctx.now,
            )

        return ProbeReading("unavailable", None, self.source_name, f"no resolution found in {target.name}", ctx.now)


class WindowTitleProbe(ResolutionProbe):
    """Parses resolution or no-signal text from a target window's title bar."""

    def __init__(self, config: ProbeConfig) -> None:
        super().__init__(f"window_title:{config.window}")
        self.config = config

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        win = ctx.windows.get(self.config.window)
        if win is None:
            return ProbeReading("unavailable", None, self.source_name, f"window {self.config.window!r} missing", ctx.now)
        if win.is_hung:
            return ProbeReading("unavailable", None, self.source_name, f"window {self.config.window!r} is hung", ctx.now)

        status, res, detail = parse_resolution_text(
            win.title,
            patterns=self.config.patterns,
            no_signal_patterns=self.config.no_signal_patterns,
        )
        return ProbeReading(status, res, self.source_name, f"title={win.title!r}: {detail}", ctx.now)


class WindowClientProbe(ResolutionProbe):
    """Fallback probe reading target window client dimensions with feedback-loop suppression.

    When the agent resizes the target window, notify_agent_move() records the expected
    client size and the committed source resolution. During the grace window and while
    the window's client size stays within self_move_tolerance_px of the expected or
    settled post-move size, the probe continues reporting the committed source
    resolution instead of interpreting the agent's own resize as a new input resolution.
    """

    def __init__(self, config: ProbeConfig) -> None:
        super().__init__(f"window_client:{config.window}")
        self.config = config
        self._last_agent_move_at: float | None = None
        self._expected_client_size: tuple[int, int] | None = None
        self._settled_client_size: tuple[int, int] | None = None
        self._committed_resolution: Resolution | None = None

    def reset(self) -> None:
        self._last_agent_move_at = None
        self._expected_client_size = None
        self._settled_client_size = None
        self._committed_resolution = None

    def notify_agent_move(
        self,
        target_name: str,
        expected_client_rect: Rect,
        applied_resolution: Resolution | None,
        now: float,
    ) -> None:
        if target_name != self.config.window:
            return
        self._last_agent_move_at = now
        self._expected_client_size = (expected_client_rect.width, expected_client_rect.height)
        self._settled_client_size = None
        if applied_resolution is not None:
            self._committed_resolution = applied_resolution

    def _matches_size(self, actual: tuple[int, int], expected: tuple[int, int] | None) -> bool:
        if expected is None:
            return False
        tol = self.config.self_move_tolerance_px
        return abs(actual[0] - expected[0]) <= tol and abs(actual[1] - expected[1]) <= tol

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        win = ctx.windows.get(self.config.window)
        if win is None:
            return ProbeReading("unavailable", None, self.source_name, f"window {self.config.window!r} missing", ctx.now)
        if win.is_hung:
            return ProbeReading("unavailable", None, self.source_name, f"window {self.config.window!r} is hung", ctx.now)
        if win.is_minimized or not win.is_visible:
            return ProbeReading(
                "unavailable", None, self.source_name, f"window {self.config.window!r} minimized/hidden", ctx.now
            )
        if win.is_user_dragging:
            return ProbeReading(
                "unavailable", None, self.source_name, f"window {self.config.window!r} user dragging", ctx.now
            )

        rect = win.client_rect
        if rect is None and self.config.use_visible_rect_fallback:
            rect = win.visible_rect or win.rect
        if rect is None:
            return ProbeReading("unavailable", None, self.source_name, "client rect unavailable", ctx.now)
        if rect.width < self.config.min_width or rect.height < self.config.min_height:
            return ProbeReading(
                "unavailable",
                None,
                self.source_name,
                f"client rect {rect.width}x{rect.height} below minimum {self.config.min_width}x{self.config.min_height}",
                ctx.now,
            )

        cur_size = (rect.width, rect.height)
        grace_s = self.config.ignore_after_agent_move_ms / 1000.0
        in_grace = self._last_agent_move_at is not None and (ctx.now - self._last_agent_move_at) <= grace_s

        if in_grace:
            if self._matches_size(cur_size, self._expected_client_size):
                self._settled_client_size = cur_size
            elif self._settled_client_size is None:
                # Capture settled size during grace in case OS clamped slightly outside tolerance
                self._settled_client_size = cur_size
            if self._committed_resolution is not None:
                return ProbeReading(
                    "ok",
                    self._committed_resolution,
                    self.source_name,
                    f"feedback guard active (grace window; client={cur_size[0]}x{cur_size[1]})",
                    ctx.now,
                )
            return ProbeReading(
                "unavailable",
                None,
                self.source_name,
                f"feedback guard active (grace window; client={cur_size[0]}x{cur_size[1]})",
                ctx.now,
            )

        if self._matches_size(cur_size, self._expected_client_size) or self._matches_size(
            cur_size, self._settled_client_size
        ):
            if self._committed_resolution is not None:
                return ProbeReading(
                    "ok",
                    self._committed_resolution,
                    self.source_name,
                    f"feedback guard matched agent-applied client size {cur_size[0]}x{cur_size[1]}",
                    ctx.now,
                )
            return ProbeReading(
                "unavailable",
                None,
                self.source_name,
                f"feedback guard ignored agent-applied client size {cur_size[0]}x{cur_size[1]}",
                ctx.now,
            )

        # Client dimensions diverged from agent-applied geometry -> genuine external resize/source change.
        self._expected_client_size = None
        self._settled_client_size = None
        res = _safe_resolution(rect.width, rect.height)
        if res is None:
            return ProbeReading("unavailable", None, self.source_name, f"implausible client size {cur_size}", ctx.now)
        self._committed_resolution = res
        return ProbeReading("ok", res, self.source_name, f"client rect {res.label}", ctx.now)


class CommandProbe(ResolutionProbe):
    """Runs an external CLI helper (no shell, bounded timeout, CREATE_NO_WINDOW on Windows)."""

    def __init__(self, config: ProbeConfig) -> None:
        super().__init__(f"command:{Path(config.args[0]).name}")
        self.config = config

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.run(
                list(self.config.args),
                cwd=str(self.config.cwd) if self.config.cwd is not None else None,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_ms / 1000.0,
                shell=False,
                check=False,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            return ProbeReading(
                "error", None, self.source_name, f"command timed out after {self.config.timeout_ms}ms", ctx.now
            )
        except OSError as exc:
            return ProbeReading("error", None, self.source_name, f"command launch failed: {exc}", ctx.now)

        output = (proc.stdout or "").strip()
        if proc.returncode != 0:
            err_snippet = (proc.stderr or output)[:200]
            return ProbeReading(
                "error",
                None,
                self.source_name,
                f"exit code {proc.returncode}: {err_snippet}",
                ctx.now,
            )

        if not output:
            return ProbeReading("unavailable", None, self.source_name, "command produced empty stdout", ctx.now)

        fmt = self.config.format
        if fmt == "json" or (fmt == "auto" and output.startswith("{")):
            try:
                data = json.loads(output)
            except json.JSONDecodeError as exc:
                if fmt == "json":
                    return ProbeReading("error", None, self.source_name, f"invalid JSON output: {exc}", ctx.now)
            else:
                status, res, detail = parse_resolution_mapping(
                    data,
                    width_key=self.config.width_key,
                    height_key=self.config.height_key,
                    refresh_key=self.config.refresh_key,
                    resolution_key=self.config.resolution_key,
                    status_key=self.config.status_key,
                )
                return ProbeReading(status, res, self.source_name, detail, ctx.now)

        status, res, detail = parse_resolution_text(
            output,
            patterns=self.config.patterns,
            no_signal_patterns=self.config.no_signal_patterns,
        )
        return ProbeReading(status, res, self.source_name, detail, ctx.now)


class HttpJsonProbe(ResolutionProbe):
    """Fetches resolution JSON from a local or network HTTP(S) endpoint."""

    def __init__(self, config: ProbeConfig) -> None:
        assert config.url is not None
        super().__init__(f"http_json:{config.url}")
        self.config = config
        self.url = config.url

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        req = urllib.request.Request(self.url, headers=dict(self.config.headers), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_ms / 1000.0) as resp:
                body = resp.read(1024 * 1024).decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return ProbeReading("error", None, self.source_name, f"HTTP request failed: {exc}", ctx.now)

        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            return ProbeReading("error", None, self.source_name, f"invalid JSON response: {exc}", ctx.now)

        status, res, detail = parse_resolution_mapping(
            data,
            width_key=self.config.width_key,
            height_key=self.config.height_key,
            refresh_key=self.config.refresh_key,
            resolution_key=self.config.resolution_key,
            status_key=self.config.status_key,
        )
        return ProbeReading(status, res, self.source_name, detail, ctx.now)


class ReplayProbe(ResolutionProbe):
    """Deterministic probe replaying configured or file-loaded resolution events."""

    def __init__(self, config: ProbeConfig) -> None:
        label = config.raw_path if config.raw_path else "inline"
        super().__init__(f"replay:{label}")
        self.config = config
        if config.path is not None:
            raw_events = load_replay_events_file(config.path)
        else:
            raw_events = config.events
        self._expanded: list[ReplayEventConfig] = []
        for ev in raw_events:
            for _ in range(ev.repeat):
                self._expanded.append(ev)
        self._cursor = 0
        self._last_reading: ProbeReading | None = None

    @property
    def total_steps(self) -> int:
        return len(self._expanded)

    def reset(self) -> None:
        self._cursor = 0
        self._last_reading = None

    def is_exhausted(self) -> bool:
        return (not self.config.loop) and self._cursor >= len(self._expanded)

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        if not self._expanded:
            return ProbeReading("unavailable", None, self.source_name, "empty replay sequence", ctx.now)

        if self._cursor >= len(self._expanded):
            if self.config.loop:
                self._cursor = 0
            elif self._last_reading is not None:
                return ProbeReading(
                    self._last_reading.status,
                    self._last_reading.resolution,
                    self.source_name,
                    f"{self._last_reading.detail} (replay end)",
                    ctx.now,
                )
            else:
                return ProbeReading("unavailable", None, self.source_name, "replay exhausted", ctx.now)

        ev = self._expanded[self._cursor]
        step_idx = self._cursor + 1
        self._cursor += 1

        res: Resolution | None = None
        if ev.status == "ok":
            assert ev.width is not None and ev.height is not None
            res = Resolution(ev.width, ev.height, ev.refresh_hz)
        detail = ev.detail or f"step {step_idx}/{len(self._expanded)}"
        reading = ProbeReading(ev.status, res, self.source_name, detail, ctx.now)
        self._last_reading = reading
        return reading


class ChainProbe(ResolutionProbe):
    """Evaluates child probes in priority order, falling back on unavailable/error."""

    def __init__(self, config: ProbeConfig, children: tuple[ResolutionProbe, ...]) -> None:
        super().__init__("chain")
        self.config = config
        self.children = children

    def reset(self) -> None:
        for child in self.children:
            child.reset()

    def notify_agent_move(
        self,
        target_name: str,
        expected_client_rect: Rect,
        applied_resolution: Resolution | None,
        now: float,
    ) -> None:
        for child in self.children:
            child.notify_agent_move(target_name, expected_client_rect, applied_resolution, now)

    def is_exhausted(self) -> bool:
        return bool(self.children) and all(c.is_exhausted() for c in self.children)

    def poll(self, ctx: ProbeContext) -> ProbeReading:
        first_no_signal: ProbeReading | None = None
        first_error: ProbeReading | None = None
        last_reading: ProbeReading | None = None

        for child in self.children:
            reading = child.poll(ctx)
            last_reading = reading
            if reading.status == "ok":
                return reading
            if reading.status == "no_signal":
                if self.config.stop_on_no_signal:
                    return reading
                if first_no_signal is None:
                    first_no_signal = reading
            elif reading.status == "error" and first_error is None:
                first_error = reading

        if first_no_signal is not None:
            return first_no_signal
        if first_error is not None:
            return first_error
        if last_reading is not None:
            return last_reading
        return ProbeReading("unavailable", None, self.source_name, "empty probe chain", ctx.now)


def build_probe(config: ProbeConfig) -> ResolutionProbe:
    """Instantiate a concrete ResolutionProbe from a validated ProbeConfig."""
    if config.type == "json_file":
        return JsonFileProbe(config)
    if config.type == "log_tail":
        return LogTailProbe(config)
    if config.type == "window_title":
        return WindowTitleProbe(config)
    if config.type == "window_client":
        return WindowClientProbe(config)
    if config.type == "command":
        return CommandProbe(config)
    if config.type == "http_json":
        return HttpJsonProbe(config)
    if config.type == "replay":
        return ReplayProbe(config)
    if config.type == "chain":
        children = tuple(build_probe(sub) for sub in config.probes)
        return ChainProbe(config, children)
    raise ValueError(f"Unsupported probe type: {config.type!r}")
