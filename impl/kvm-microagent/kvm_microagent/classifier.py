"""Deterministic timing/aspect classification and Problem (c) scaler-fill status computation."""

from __future__ import annotations

from typing import Dict

from .models import (
    AspectClass,
    ClassifiedTiming,
    InputTiming,
    ScalerFillStatus,
    SignalState,
    TargetSpec,
)

# Known BIOS / POST / UEFI / recovery resolutions that should never cause a booting PC to be hidden.
_BIOS_RESOLUTIONS = {
    (640, 480),
    (720, 400),
    (800, 600),
    (1024, 768),
    (1280, 720),
    (1280, 1024),
}


def classify_timing(timing: InputTiming) -> ClassifiedTiming:
    """Classify an external PC input timing deterministically.

    Intermediate / unstable states (SourceState.Setting, !SyncLock, 0x0 with SignalOk)
    are explicitly marked is_stable_candidate=False so the controller never reacts mid-modeset.
    """
    if timing.signal_state in (
        SignalState.NO_SIGNAL,
        SignalState.UNPLUGGED,
        SignalState.NONE,
        SignalState.NOT_SUPPORT,
    ):
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.NO_SIGNAL,
            is_stable_candidate=True,
            reason=f"signal_state={timing.signal_state.value}",
        )

    if timing.signal_state == SignalState.SETTING or not timing.sync_lock:
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.INTERMEDIATE,
            is_stable_candidate=False,
            reason=f"transient signal_state={timing.signal_state.value} sync_lock={timing.sync_lock}",
        )

    w, h = timing.width, timing.height
    if w <= 0 or h <= 0:
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.INTERMEDIATE,
            is_stable_candidate=False,
            reason="zero_dimensions_with_signal_ok",
        )

    if h > w:
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.PORTRAIT,
            is_stable_candidate=True,
            reason=f"portrait {w}x{h}",
        )

    if (w, h) in _BIOS_RESOLUTIONS:
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.BIOS_OR_BOOT,
            is_stable_candidate=True,
            reason=f"bios_or_boot {w}x{h}@{timing.refresh_hz}Hz",
        )

    ratio = w / float(h)

    # 32:9 class (e.g. 3840x1080, 5120x1440, 1920x540)
    if 3.20 <= ratio <= 3.75:
        if w <= 1920 and h <= 600:
            return ClassifiedTiming(
                timing=timing,
                aspect_class=AspectClass.ULTRAWIDE_32_9_HALF,
                is_stable_candidate=True,
                reason=f"half_32_9 {w}x{h}@{timing.refresh_hz}Hz (ratio={ratio:.2f})",
            )
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.ULTRAWIDE_32_9,
            is_stable_candidate=True,
            reason=f"32_9 {w}x{h}@{timing.refresh_hz}Hz (ratio={ratio:.2f})",
        )

    # 21:9 class (e.g. 2560x1080 = 2.37, 3440x1440 = 2.39, 3840x1600 = 2.40)
    if 2.15 <= ratio <= 2.65:
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.ULTRAWIDE_21_9,
            is_stable_candidate=True,
            reason=f"21_9 {w}x{h}@{timing.refresh_hz}Hz (ratio={ratio:.2f})",
        )

    # 16:9 / 16:10 class (1920x1080, 2560x1440, 3840x2160)
    if 1.55 <= ratio <= 1.90:
        if w >= 3840 and h >= 2160:
            return ClassifiedTiming(
                timing=timing,
                aspect_class=AspectClass.STANDARD_16_9_4K,
                is_stable_candidate=True,
                reason=f"4k_16_9 {w}x{h}@{timing.refresh_hz}Hz",
            )
        return ClassifiedTiming(
            timing=timing,
            aspect_class=AspectClass.STANDARD_16_9,
            is_stable_candidate=True,
            reason=f"16_9 {w}x{h}@{timing.refresh_hz}Hz",
        )

    return ClassifiedTiming(
        timing=timing,
        aspect_class=AspectClass.OTHER,
        is_stable_candidate=True,
        reason=f"other {w}x{h}@{timing.refresh_hz}Hz (ratio={ratio:.2f})",
    )


def evaluate_scaler_fill_status(
    classifications: Dict[str, ClassifiedTiming],
    target: TargetSpec,
    stacked_overlay_active: bool,
) -> Dict[str, ScalerFillStatus]:
    """Explicitly report Problem (c) hardware scaler fill status per source.

    Evidence basis (HANDOFF.md §1/§4, Probe v2 diag-win-5/6/7):
    - In single-input mode (Multi View OFF), Ark Gen 2 renders 3840x2160 natively and supports
      GameBar 32:9/21:9 full-width fill via avoc_set_wide_gaming.
    - In dual-PBP Multi View (including stacked MVLayout2Screen.stacked.json), tvvideosink-area
      clamps both subsurfaces to 16:9 (1934x1088 top / 1906x1072 bottom). Therefore ultrawide
      (32:9 / 21:9) signals in dual-PBP MUST be flagged SLOT_MOVED_SCALER_CLAMPED_16_9.
    """
    result: Dict[str, ScalerFillStatus] = {}
    is_pip = target.layout_id.startswith("L_PIP_")
    is_multi_pbp = target.mode == "multiview" and len(target.slots) >= 2

    for source, c in classifications.items():
        if c.aspect_class == AspectClass.NO_SIGNAL:
            result[source] = ScalerFillStatus.UNCHANGED_NO_SIGNAL
            continue

        if target.mode == "single_input":
            if source == target.single_input_source:
                result[source] = ScalerFillStatus.FULL_NATIVE_SINGLE_VIEW
            else:
                result[source] = ScalerFillStatus.UNCHANGED_NO_SIGNAL
            continue

        if source not in target.slots:
            result[source] = ScalerFillStatus.UNCHANGED_NO_SIGNAL
            continue

        is_ultrawide = c.aspect_class in (
            AspectClass.ULTRAWIDE_32_9,
            AspectClass.ULTRAWIDE_32_9_HALF,
            AspectClass.ULTRAWIDE_21_9,
        )

        if is_pip:
            small_slot_idx = 1 if "_LS_" in target.layout_id else 0
            if target.slots.index(source) == small_slot_idx:
                result[source] = (
                    ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9
                    if is_ultrawide
                    else ScalerFillStatus.PIP_INSET_16_9
                )
            else:
                result[source] = (
                    ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9
                    if is_ultrawide
                    else ScalerFillStatus.FULL_NATIVE_16_9_SLOT
                )
            continue

        if is_multi_pbp and is_ultrawide:
            # Even with stacked_overlay_active=True (240x68 / 240x67 panes), Probe v2 proved
            # tvvideosink-area clamps HWC VD to 1934x1088 / 1906x1072 (16:9).
            _ = stacked_overlay_active
            result[source] = ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9
        elif is_ultrawide and target.layout_id.startswith("L_SINGLEVIEW_"):
            # Inside Multi View SingleView, PBP/sub-viewer clamp still requires live check;
            # conservatively flag as clamped until proven otherwise.
            result[source] = ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9
        else:
            result[source] = ScalerFillStatus.FULL_NATIVE_16_9_SLOT

    return result
