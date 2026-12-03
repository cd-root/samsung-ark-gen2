"""Core immutable data models for the Ark Gen 2 KVM / Multi View microagent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Mapping, Optional, Tuple


class SignalState(str, Enum):
    """Maps Tizen.TV.Broadcast.TVService.Types.SourceState + physical unplug."""

    NONE = "none"
    SETTING = "setting"
    SIGNAL_OK = "signal_ok"
    NO_SIGNAL = "no_signal"
    NOT_SUPPORT = "not_support"
    UNPLUGGED = "unplugged"


class AspectClass(str, Enum):
    """Canonical classification of an external PC input's active timing."""

    NO_SIGNAL = "no_signal"
    INTERMEDIATE = "intermediate"
    BIOS_OR_BOOT = "bios_or_boot"
    STANDARD_16_9 = "standard_16_9"
    STANDARD_16_9_4K = "standard_16_9_4k"
    ULTRAWIDE_21_9 = "ultrawide_21_9"
    ULTRAWIDE_32_9 = "ultrawide_32_9"
    ULTRAWIDE_32_9_HALF = "ultrawide_32_9_half"
    PORTRAIT = "portrait"
    OTHER = "other"


class ScalerFillStatus(str, Enum):
    """Explicit separation of Problem (c) (hardware scaler fill) from Problems (a)/(b)."""

    FULL_NATIVE_SINGLE_VIEW = "full_native_single_view"
    FULL_NATIVE_16_9_SLOT = "full_native_16_9_slot"
    SLOT_MOVED_SCALER_CLAMPED_16_9 = "slot_moved_scaler_clamped_16_9"
    PIP_INSET_16_9 = "pip_inset_16_9"
    UNCHANGED_NO_SIGNAL = "unchanged_no_signal"


class DecisionOutcome(str, Enum):
    """Outcome of a single controller reconciliation tick."""

    APPLY = "apply"
    NO_OP_ALREADY_RECONCILED = "no_op_already_reconciled"
    DEBOUNCING = "debouncing"
    SUPPRESSED_MANUAL_OVERRIDE = "suppressed_manual_override"
    SUPPRESSED_CONTROL_MODE = "suppressed_control_mode"
    SUPPRESSED_ALL_NO_SIGNAL = "suppressed_all_no_signal"
    NO_RULE_MATCHED = "no_rule_matched"


@dataclass(frozen=True)
class InputTiming:
    """Per-source active signal and timing snapshot (from TVS IAVControl + ISourceControl)."""

    source: str  # Canonical Ark source name: e.g. "DisplayPort", "HDMI2"
    signal_state: SignalState
    width: int = 0
    height: int = 0
    refresh_hz: int = 0
    sync_lock: bool = True
    interlaced: bool = False
    sub_id: Optional[int] = None  # TVS Profile.Main subId (0, 1, 2...) when active

    @property
    def aspect_ratio(self) -> float:
        if self.width <= 0 or self.height <= 0:
            return 0.0
        return self.width / float(self.height)


@dataclass(frozen=True)
class ClassifiedTiming:
    """Deterministic classification result for one PC input."""

    timing: InputTiming
    aspect_class: AspectClass
    is_stable_candidate: bool
    reason: str


@dataclass(frozen=True)
class UsbHubMapping:
    """Observed Ark USB hub upstream configuration from vconf.

    Mirrors MSView/MSView.Controls.Mouse/USBHubControl.cs:
    - usb_hub1..4_connection bitmask over [HDMI1, HDMI2, HDMI3, HDMI4, DisplayPort]
    - memory/sysman/usb_upstream1..4 connection flags (0/1)
    - db/menu/connection/external_device_manager/usb_source_setup (0=Auto)
    """

    auto_setup: bool
    source_to_upstream: Mapping[str, int]  # e.g. {"DisplayPort": 1, "HDMI2": 3}
    connected_upstreams: Tuple[int, ...]   # upstream indices 1..4 with usb_upstreamN == 1
    pc_labeled_sources: Tuple[str, ...] = ("DisplayPort", "HDMI2")

    def resolve_upstream(self, source: str) -> Optional[int]:
        """Return UsbPortUpstream enum integer (1..4) if mapped and physically connected."""
        idx = self.source_to_upstream.get(source)
        if idx is None:
            return None
        if idx not in self.connected_upstreams:
            return None
        return idx


@dataclass(frozen=True)
class MonitorState:
    """Observed live Multi View / KVM state of the Ark Gen 2.

    Explicitly separates the five Ark identity domains:
    1. physical source ("DisplayPort", "HDMI2")
    2. screen slot (index 0 -> Screen1, index 1 -> Screen2)
    3. viewer instance (slot_viewer_apps / source_to_viewer_app, e.g. org.tizen.tv-viewer-sub1)
    4. TVS handle (source_to_sub_id: Profile.Main subId / RscID)
    5. USB upstream (usb_upstream + usb_mapping; write-only from managed side -> usb_upstream_known)
    """

    multiview_on: bool
    layout_id: str  # "" when single_input; e.g. "L_Screen2_DEFAULT_LL"
    slots: Tuple[str, ...]  # Ordered by Screen1, Screen2, ... e.g. ("DisplayPort", "HDMI2")
    focused_screen: str  # "Screen1", "Screen2", or "" in single_input
    control_mode_active: bool = False
    single_input_source: str = ""  # Active physical source when multiview_on == False
    usb_upstream: int = 0  # UsbPortUpstream: 0=TIZEN, 1..4=HUB1..HUB4
    usb_upstream_known: bool = True  # False when unobserved (UsbDevice.SetUsbSource is write-only)
    stacked_overlay_active: bool = False
    usb_mapping: Optional[UsbHubMapping] = None
    slot_viewer_apps: Tuple[str, ...] = ()
    source_to_viewer_app: Mapping[str, str] = field(default_factory=dict)
    source_to_sub_id: Mapping[str, int] = field(default_factory=dict)

    def signature(self) -> Tuple[object, ...]:
        """Comparable state signature for no-op suppression & manual-override detection."""
        return (
            self.multiview_on,
            self.layout_id,
            self.slots,
            self.focused_screen,
            self.single_input_source if not self.multiview_on else "",
            self.usb_upstream if self.usb_upstream_known else -1,
        )


@dataclass(frozen=True)
class TargetSpec:
    """Desired Multi View layout + KVM focus target produced by the rule engine."""

    rule_id: str
    mode: str  # "multiview" or "single_input"
    layout_id: str  # "" when mode == "single_input"
    slots: Tuple[str, ...]  # ("DisplayPort", "HDMI2") or ("DisplayPort",)
    focus_screen: str  # "Screen1", "Screen2", "keep", or ""
    kvm_usb_policy: str  # "follow_focus", "keep", "tizen", or "explicit:<source>"
    single_input_source: str = ""
    preserve_boot_kvm: bool = False
    notes: str = ""


@dataclass(frozen=True)
class PlannedAction:
    """One concrete, evidence-mapped monitor action (layout, focus, or KVM USB)."""

    category: str  # "layout" (problem a) or "kvm" (problem b)
    action_type: str  # e.g. "saved_preview_relaunch", "external_launch", "exit_multiview", "change_focus", "control_mode_off", "set_usb_source", "set_single_source"
    entry_point: str  # Exact Ark/Tizen API, AppControl, or D-Bus method
    verified_live: bool  # True if already proven live on Ark; False if pending E1-E3
    parameters: Dict[str, object] = field(default_factory=dict)
    dry_run_command: str = ""


@dataclass(frozen=True)
class ReconciliationPlan:
    """Complete deterministic decision output for one tick."""

    timestamp_ms: int
    outcome: DecisionOutcome
    matched_rule_id: Optional[str]
    classifications: Dict[str, ClassifiedTiming]
    target: Optional[TargetSpec]
    actions: Tuple[PlannedAction, ...]
    scaler_fill_by_source: Dict[str, ScalerFillStatus]
    warnings: Tuple[str, ...] = ()
    reason: str = ""
