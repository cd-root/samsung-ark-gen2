"""Core domain models for the capture-card window layout microagent."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Literal

ProbeStatus = Literal["ok", "no_signal", "unavailable", "error"]
AspectMode = Literal["fit", "fill", "stretch", "passthrough"]
AlignMode = Literal[
    "top-left",
    "top-center",
    "top-right",
    "center-left",
    "center",
    "center-right",
    "bottom-left",
    "bottom-center",
    "bottom-right",
]
ClampMode = Literal["display", "slot", "none"]
FrameCompensationMode = Literal["dwm", "client", "none"]
DisplayAreaMode = Literal["work_area", "bounds"]
SignalLostAction = Literal["hold", "move_to_slot"]


@dataclass(frozen=True)
class Rect:
    """Axis-aligned screen rectangle in physical pixel coordinates (signed origins allowed)."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    @property
    def aspect_ratio(self) -> float:
        if self.height <= 0:
            return 0.0
        return self.width / self.height

    def intersection_area(self, other: Rect) -> int:
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return 0
        return (right - left) * (bottom - top)

    def approx_equal(self, other: Rect, tolerance_px: int = 0) -> bool:
        return (
            abs(self.x - other.x) <= tolerance_px
            and abs(self.y - other.y) <= tolerance_px
            and abs(self.width - other.width) <= tolerance_px
            and abs(self.height - other.height) <= tolerance_px
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    def format_short(self) -> str:
        return f"{self.width}x{self.height}@({self.x},{self.y})"


@dataclass(frozen=True)
class FrameMargins:
    """Margins between raw outer window bounds and visible/client inner bounds."""

    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0

    def expand(self, inner: Rect) -> Rect:
        """Convert desired inner rect into raw outer window rect."""
        return Rect(
            x=inner.x - self.left,
            y=inner.y - self.top,
            width=max(1, inner.width + self.left + self.right),
            height=max(1, inner.height + self.top + self.bottom),
        )

    def shrink(self, outer: Rect) -> Rect:
        """Convert raw outer window rect into inner rect."""
        return Rect(
            x=outer.x + self.left,
            y=outer.y + self.top,
            width=max(1, outer.width - self.left - self.right),
            height=max(1, outer.height - self.top - self.bottom),
        )


@dataclass(frozen=True)
class Resolution:
    """Detected video input resolution and optional refresh rate."""

    width: int
    height: int
    refresh_hz: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.width, bool) or isinstance(self.height, bool):
            raise ValueError("Resolution width and height must be integers, not bool")
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"Resolution must be positive, got {self.width}x{self.height}")
        if self.refresh_hz is not None:
            if (
                isinstance(self.refresh_hz, bool)
                or not math.isfinite(self.refresh_hz)
                or self.refresh_hz <= 0
            ):
                raise ValueError(f"refresh_hz must be a positive finite number, got {self.refresh_hz!r}")

    @property
    def aspect_ratio(self) -> float:
        return self.width / self.height

    @property
    def key(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def label(self) -> str:
        if self.refresh_hz is not None:
            hz_str = f"{self.refresh_hz:g}"
            return f"{self.width}x{self.height}@{hz_str}Hz"
        return f"{self.width}x{self.height}"


@dataclass(frozen=True)
class ProbeReading:
    """Single poll result from a resolution probe."""

    status: ProbeStatus
    resolution: Resolution | None = None
    source: str = ""
    detail: str = ""
    timestamp: float = 0.0

    def __post_init__(self) -> None:
        if self.status == "ok" and self.resolution is None:
            raise ValueError("ProbeReading with status='ok' requires a resolution")

    @property
    def state_key(self) -> str | tuple[int, int]:
        if self.status == "ok" and self.resolution is not None:
            return self.resolution.key
        return self.status


@dataclass(frozen=True)
class MonitorInfo:
    """Physical display monitor geometry."""

    id: str
    index: int
    primary: bool
    bounds: Rect
    work_area: Rect
    dpi: int | None = None
    friendly_name: str = ""

    def area_rect(self, mode: DisplayAreaMode) -> Rect:
        return self.bounds if mode == "bounds" else self.work_area


@dataclass(frozen=True)
class WindowInfo:
    """Discovered top-level (or child) window metadata."""

    hwnd: int
    title: str
    class_name: str
    process_name: str
    pid: int
    rect: Rect
    visible_rect: Rect | None = None
    client_rect: Rect | None = None
    frame_margins: FrameMargins = field(default_factory=FrameMargins)
    client_margins: FrameMargins = field(default_factory=FrameMargins)
    is_minimized: bool = False
    is_maximized: bool = False
    is_visible: bool = True
    is_user_dragging: bool = False
    topmost: bool = False
    is_hung: bool = False
    is_cloaked: bool = False
    is_tool_window: bool = False
    is_owned: bool = False
    normal_rect: Rect | None = None
    process_create_time: int | None = None
    dpi: int | None = None

    def effective_rect(self, compensation: FrameCompensationMode) -> Rect:
        if compensation == "dwm":
            return self.visible_rect if self.visible_rect is not None else self.frame_margins.shrink(self.rect)
        if compensation == "client":
            return self.client_rect if self.client_rect is not None else self.client_margins.shrink(self.rect)
        return self.rect

    def margins_for(self, compensation: FrameCompensationMode) -> FrameMargins:
        if compensation == "dwm":
            return self.frame_margins
        if compensation == "client":
            return self.client_margins
        return FrameMargins()


@dataclass(frozen=True)
class MovePlan:
    """Computed window move/resize operation ready for execution or dry-run logging."""

    target_name: str
    hwnd: int
    rule_name: str
    slot_name: str
    monitor_id: str
    current_rect: Rect
    desired_rect: Rect
    apply_rect: Rect
    topmost: bool | None
    restore_if_maximized: bool
    is_noop: bool
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WindowSnapshot:
    """Pre-agent window geometry & identity snapshot for rollback / restore-on-exit."""

    target_name: str
    hwnd: int
    rect: Rect
    is_minimized: bool
    is_maximized: bool
    topmost: bool
    pid: int = 0
    process_name: str = ""
    process_create_time: int | None = None
    normal_rect: Rect | None = None
    captured_at: float = 0.0
