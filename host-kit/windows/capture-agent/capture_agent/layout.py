"""Layout rule matching, monitor selection, and rectangle/aspect calculation."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .config import (
    AppConfig,
    CompanionPlacementConfig,
    MatchConfig,
    MonitorSelectorConfig,
    RuleConfig,
    SlotConfig,
)
from .models import (
    AlignMode,
    AspectMode,
    MonitorInfo,
    MovePlan,
    Rect,
    Resolution,
    WindowInfo,
)


class LayoutError(RuntimeError):
    """Raised when a target monitor or layout rectangle cannot be resolved."""


def _primary_monitor(monitors: Sequence[MonitorInfo]) -> MonitorInfo:
    for m in monitors:
        if m.primary:
            return m
    return monitors[0]


def select_monitor(
    selector: MonitorSelectorConfig,
    monitors: Sequence[MonitorInfo],
    window: WindowInfo | None = None,
) -> MonitorInfo:
    """Resolve a MonitorSelectorConfig against the currently attached monitors."""
    if not monitors:
        raise LayoutError(f"Monitor selector {selector.name!r}: no monitors available")

    kind = selector.selector
    if kind == "primary":
        return _primary_monitor(monitors)

    if kind == "index":
        assert selector.index is not None
        for m in monitors:
            if m.index == selector.index:
                return m
        if 0 <= selector.index < len(monitors):
            return monitors[selector.index]
        if selector.fallback_to_primary:
            return _primary_monitor(monitors)
        raise LayoutError(f"Monitor selector {selector.name!r}: monitor index {selector.index} not found")

    if kind == "device_name":
        exact_matches: list[MonitorInfo] = []
        partial_matches: list[MonitorInfo] = []
        needle = selector.device_name.casefold() if selector.device_name else None
        regex = selector.device_name_regex
        for m in monitors:
            haystacks = [m.id, m.friendly_name]
            regex_ok = True
            if regex is not None:
                regex_ok = any(bool(regex.search(h)) for h in haystacks if h)
            if not regex_ok:
                continue
            if needle is not None:
                if any(h.casefold() == needle for h in haystacks if h):
                    exact_matches.append(m)
                elif any(needle in h.casefold() for h in haystacks if h):
                    partial_matches.append(m)
            else:
                exact_matches.append(m)
        if exact_matches:
            return exact_matches[0]
        if partial_matches:
            return partial_matches[0]
        if selector.fallback_to_primary:
            return _primary_monitor(monitors)
        raise LayoutError(
            f"Monitor selector {selector.name!r}: no monitor matched device_name={selector.device_name!r}"
        )

    if kind == "resolution":
        assert selector.width is not None and selector.height is not None
        tol = selector.tolerance_px
        candidates: list[tuple[int, int, MonitorInfo]] = []
        for idx, m in enumerate(monitors):
            dw = abs(m.bounds.width - selector.width)
            dh = abs(m.bounds.height - selector.height)
            if dw <= tol and dh <= tol:
                # Prefer smallest delta, then primary, then discovery order
                candidates.append((dw + dh, 0 if m.primary else 1, m))
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1], item[2].index))
            return candidates[0][2]
        if selector.fallback_to_primary:
            return _primary_monitor(monitors)
        raise LayoutError(
            f"Monitor selector {selector.name!r}: no monitor matched resolution "
            f"{selector.width}x{selector.height} (±{tol}px)"
        )

    if kind == "window":
        if window is not None:
            best_mon: MonitorInfo | None = None
            best_area = 0
            for m in monitors:
                area = window.rect.intersection_area(m.bounds)
                if area > best_area:
                    best_area = area
                    best_mon = m
            if best_mon is not None:
                return best_mon
        if selector.fallback_to_primary:
            return _primary_monitor(monitors)
        raise LayoutError(f"Monitor selector {selector.name!r}: unable to resolve monitor containing window")

    raise LayoutError(f"Unsupported monitor selector kind: {kind!r}")


def rule_matches_resolution(resolution: Resolution, match: MatchConfig) -> bool:
    """Return True iff every configured condition in MatchConfig holds for resolution."""
    if match.exact and (resolution.width, resolution.height) not in match.exact:
        return False
    if match.width_min is not None and resolution.width < match.width_min:
        return False
    if match.width_max is not None and resolution.width > match.width_max:
        return False
    if match.height_min is not None and resolution.height < match.height_min:
        return False
    if match.height_max is not None and resolution.height > match.height_max:
        return False

    ar = resolution.aspect_ratio
    if match.aspect is not None:
        rel_diff = abs(ar - match.aspect) / match.aspect
        if rel_diff > match.aspect_tolerance + 1e-9:
            return False
    if match.aspect_min is not None and ar < match.aspect_min - 1e-9:
        return False
    if match.aspect_max is not None and ar > match.aspect_max + 1e-9:
        return False

    if match.refresh_min is not None or match.refresh_max is not None:
        if resolution.refresh_hz is None:
            return False
        if match.refresh_min is not None and resolution.refresh_hz < match.refresh_min - 1e-6:
            return False
        if match.refresh_max is not None and resolution.refresh_hz > match.refresh_max + 1e-6:
            return False

    return True


def match_rule(resolution: Resolution, rules: Sequence[RuleConfig]) -> RuleConfig | None:
    """Select the highest-priority enabled rule matching resolution, or the fallback rule."""
    indexed_non_fallback: list[tuple[int, int, RuleConfig]] = []
    fallback_rule: RuleConfig | None = None
    for idx, rule in enumerate(rules):
        if not rule.enabled:
            continue
        if rule.fallback:
            fallback_rule = rule
        else:
            indexed_non_fallback.append((-rule.priority, idx, rule))

    indexed_non_fallback.sort(key=lambda item: (item[0], item[1]))
    for _, _, rule in indexed_non_fallback:
        assert rule.match is not None
        if rule_matches_resolution(resolution, rule.match):
            return rule

    return fallback_rule


def resolve_slot_rect(slot: SlotConfig, monitor: MonitorInfo) -> Rect:
    """Resolve slot coordinates (pixel or normalized) and padding into physical pixels."""
    area_rect = monitor.area_rect(slot.area)
    if slot.units == "pixels":
        if slot.monitor_relative:
            raw = Rect(
                x=area_rect.x + int(slot.x),
                y=area_rect.y + int(slot.y),
                width=int(slot.width),
                height=int(slot.height),
            )
        else:
            raw = Rect(
                x=int(slot.x),
                y=int(slot.y),
                width=int(slot.width),
                height=int(slot.height),
            )
    else:
        left = area_rect.x + round(slot.x * area_rect.width)
        top = area_rect.y + round(slot.y * area_rect.height)
        right = area_rect.x + round((slot.x + slot.width) * area_rect.width)
        bottom = area_rect.y + round((slot.y + slot.height) * area_rect.height)
        raw = Rect(
            x=left,
            y=top,
            width=max(1, right - left),
            height=max(1, bottom - top),
        )

    padded_w = max(1, raw.width - slot.padding.left - slot.padding.right)
    padded_h = max(1, raw.height - slot.padding.top - slot.padding.bottom)
    return Rect(
        x=raw.x + slot.padding.left,
        y=raw.y + slot.padding.top,
        width=padded_w,
        height=padded_h,
    )


def compute_aspect_size(
    slot_rect: Rect,
    source_resolution: Resolution | None,
    window_rect: Rect | None,
    aspect_mode: AspectMode,
) -> tuple[int, int]:
    """Compute target (width, height) inside slot_rect according to aspect_mode."""
    if aspect_mode == "stretch":
        return (slot_rect.width, slot_rect.height)

    if aspect_mode == "passthrough":
        if source_resolution is not None:
            return (source_resolution.width, source_resolution.height)
        if window_rect is not None and window_rect.width > 0 and window_rect.height > 0:
            return (window_rect.width, window_rect.height)
        return (slot_rect.width, slot_rect.height)

    if source_resolution is not None:
        target_ar = source_resolution.aspect_ratio
    elif window_rect is not None and window_rect.height > 0 and window_rect.width > 0:
        target_ar = window_rect.aspect_ratio
    else:
        target_ar = slot_rect.aspect_ratio

    if target_ar <= 0 or slot_rect.height <= 0:
        return (slot_rect.width, slot_rect.height)

    slot_ar = slot_rect.width / slot_rect.height
    if abs(target_ar - slot_ar) <= 1e-9:
        return (slot_rect.width, slot_rect.height)

    if aspect_mode == "fit":
        if target_ar > slot_ar:
            width = slot_rect.width
            height = max(1, min(slot_rect.height, round(width / target_ar)))
        else:
            height = slot_rect.height
            width = max(1, min(slot_rect.width, round(height * target_ar)))
        return (width, height)

    # fill: cover the slot while preserving aspect ratio
    if target_ar > slot_ar:
        height = slot_rect.height
        width = max(slot_rect.width, round(height * target_ar))
    else:
        width = slot_rect.width
        height = max(slot_rect.height, round(width / target_ar))
    return (width, height)


def align_rect(slot_rect: Rect, width: int, height: int, align: AlignMode) -> Rect:
    """Position a width x height rectangle inside slot_rect using AlignMode."""
    if align == "center":
        v_align, h_align = "center", "center"
    else:
        v_align, h_align = align.split("-", 1)

    if h_align == "left":
        x = slot_rect.x
    elif h_align == "right":
        x = slot_rect.right - width
    else:
        x = slot_rect.x + (slot_rect.width - width) // 2

    if v_align == "top":
        y = slot_rect.y
    elif v_align == "bottom":
        y = slot_rect.bottom - height
    else:
        y = slot_rect.y + (slot_rect.height - height) // 2
    return Rect(x=x, y=y, width=max(1, width), height=max(1, height))


def snap_rect(rect: Rect, container: Rect, snap_px: int) -> Rect:
    """Snap rectangle edges within snap_px to the edges of container."""
    if snap_px <= 0:
        return rect

    x, width = rect.x, rect.width
    near_left = abs(rect.x - container.x) <= snap_px
    near_right = abs(rect.right - container.right) <= snap_px
    if near_left and near_right:
        x = container.x
        width = container.width
    elif near_left:
        x = container.x
    elif near_right:
        x = container.right - width

    y, height = rect.y, rect.height
    near_top = abs(rect.y - container.y) <= snap_px
    near_bottom = abs(rect.bottom - container.bottom) <= snap_px
    if near_top and near_bottom:
        y = container.y
        height = container.height
    elif near_top:
        y = container.y
    elif near_bottom:
        y = container.bottom - height

    return Rect(x=x, y=y, width=max(1, width), height=max(1, height))


def clamp_rect(rect: Rect, bounds: Rect) -> Rect:
    """Clamp rectangle inside bounds, preserving size up to bounds dimensions (handles negative coordinates)."""
    width = max(1, min(rect.width, bounds.width))
    height = max(1, min(rect.height, bounds.height))
    x = max(bounds.x, min(rect.x, bounds.right - width))
    y = max(bounds.y, min(rect.y, bounds.bottom - height))
    return Rect(x=x, y=y, width=width, height=height)


def compute_desired_rect(
    *,
    slot: SlotConfig,
    monitor: MonitorInfo,
    source_resolution: Resolution | None,
    window_rect: Rect | None = None,
    aspect_mode_override: AspectMode | None = None,
    align_override: AlignMode | None = None,
) -> tuple[Rect, Rect]:
    """Compute (desired_effective_rect, resolved_slot_rect) before frame compensation."""
    slot_rect = resolve_slot_rect(slot, monitor)
    area_rect = monitor.area_rect(slot.area)
    aspect_mode = aspect_mode_override if aspect_mode_override is not None else slot.aspect_mode
    align = align_override if align_override is not None else slot.align

    width, height = compute_aspect_size(slot_rect, source_resolution, window_rect, aspect_mode)
    desired = align_rect(slot_rect, width, height, align)

    if slot.snap_px > 0:
        desired = snap_rect(desired, slot_rect, slot.snap_px)
        if slot.clamp == "display":
            desired = snap_rect(desired, area_rect, slot.snap_px)

    if slot.clamp == "slot":
        desired = clamp_rect(desired, slot_rect)
    elif slot.clamp == "display":
        desired = clamp_rect(desired, area_rect)

    return desired, slot_rect


def build_move_plan(
    *,
    config: AppConfig,
    target_name: str,
    window: WindowInfo,
    monitors: Sequence[MonitorInfo],
    slot_name: str,
    rule_name: str,
    reason: str,
    source_resolution: Resolution | None = None,
    aspect_mode_override: AspectMode | None = None,
    align_override: AlignMode | None = None,
    topmost_override: bool | None = None,
    is_companion: bool = False,
) -> MovePlan:
    """Construct a complete MovePlan including frame compensation and no-op tolerance check."""
    slot = config.slots[slot_name]
    mon_selector = config.monitors[slot.monitor]
    monitor = select_monitor(mon_selector, monitors, window=window)

    current_effective = window.effective_rect(slot.frame_compensation)
    desired_rect, slot_rect = compute_desired_rect(
        slot=slot,
        monitor=monitor,
        source_resolution=source_resolution,
        window_rect=current_effective,
        aspect_mode_override=aspect_mode_override,
        align_override=align_override,
    )

    margins = window.margins_for(slot.frame_compensation)
    apply_rect = margins.expand(desired_rect)
    effective_topmost = topmost_override if topmost_override is not None else slot.topmost

    tol = config.agent.position_tolerance_px
    rect_matches = current_effective.approx_equal(desired_rect, tolerance_px=tol)
    topmost_matches = (effective_topmost is None) or (window.topmost == effective_topmost)
    needs_unmaximize = window.is_maximized and slot.restore_if_maximized
    is_noop = rect_matches and topmost_matches and not needs_unmaximize

    meta: dict[str, Any] = {
        "aspect_mode": aspect_mode_override if aspect_mode_override is not None else slot.aspect_mode,
        "align": align_override if align_override is not None else slot.align,
        "frame_compensation": slot.frame_compensation,
        "slot_rect": slot_rect.to_dict(),
        "monitor_area": monitor.area_rect(slot.area).to_dict(),
        "is_companion": is_companion,
    }
    if source_resolution is not None:
        meta["resolution"] = source_resolution.label

    return MovePlan(
        target_name=target_name,
        hwnd=window.hwnd,
        rule_name=rule_name,
        slot_name=slot_name,
        monitor_id=monitor.id,
        current_rect=current_effective,
        desired_rect=desired_rect,
        apply_rect=apply_rect,
        topmost=effective_topmost,
        restore_if_maximized=slot.restore_if_maximized,
        is_noop=is_noop,
        reason=reason,
        metadata=meta,
    )


def build_companion_move_plan(
    *,
    config: AppConfig,
    placement: CompanionPlacementConfig,
    window: WindowInfo,
    monitors: Sequence[MonitorInfo],
    rule_name: str,
    reason: str,
) -> MovePlan:
    """Build a MovePlan for a companion window (defaults to slot aspect_mode; no video source)."""
    return build_move_plan(
        config=config,
        target_name=placement.window_name,
        window=window,
        monitors=monitors,
        slot_name=placement.slot,
        rule_name=rule_name,
        reason=reason,
        source_resolution=None,
        aspect_mode_override=placement.aspect_mode,
        align_override=placement.align,
        topmost_override=placement.topmost,
        is_companion=True,
    )
