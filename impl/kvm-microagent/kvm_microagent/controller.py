"""Stateful deterministic reconciliation core for the Ark Gen 2 KVM / Multi View microagent.

Enforces:
- per-source stability debounce (separate normal vs no-signal settle windows);
- intermediate timing / sync_lock=False rejection;
- manual-override detection & cooldown (never fights user Ark Dial / remote changes);
- active Control Mode & popup/OSD guards;
- both-PC no-signal pass-through (never interferes with Ark 10s DPMS standby);
- rate-limiting & error circuit breaker (never polluted by unapplied dry-run ticks);
- strict separation of (a) layout actions, (b) KVM focus/USB actions, and (c) scaler-fill status;
- explicit viewer-instance preservation across SavedPreview slot swaps;
- explicit owner-armed gating (dry-run by default).
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple

from .classifier import classify_timing, evaluate_scaler_fill_status
from .models import (
    AspectClass,
    ClassifiedTiming,
    DecisionOutcome,
    InputTiming,
    MonitorState,
    PlannedAction,
    ReconciliationPlan,
    ScalerFillStatus,
    SignalState,
    TargetSpec,
)
from .rules import AgentConfig, evaluate_rules

# Pool of tv-viewer sub-instances (MVMultiHDMIConstants.SubType.Sub1..4).
DEFAULT_SUB_APP_POOL = (
    "org.tizen.tv-viewer-sub1",
    "org.tizen.tv-viewer-sub2",
    "org.tizen.tv-viewer-sub3",
    "org.tizen.tv-viewer-sub4",
)
_SUB_APP_RE = re.compile(r"org\.tizen\.tv-viewer-sub(\d+)$")


@dataclass
class _SourceDebounceSlot:
    committed: Optional[ClassifiedTiming] = None
    pending: Optional[ClassifiedTiming] = None
    pending_since_ms: int = 0


def _timing_key(c: ClassifiedTiming) -> Tuple[object, ...]:
    t = c.timing
    return (c.aspect_class, t.signal_state, t.width, t.height, t.refresh_hz)


def _resolve_viewer_app_ids(
    desired_slots: Tuple[str, ...],
    monitor: MonitorState,
    preserve_existing: bool,
) -> Tuple[str, ...]:
    """Resolve tv-viewer-subN app IDs for desired_slots.

    When hot-reconfiguring via SavedPreview (preserve_existing=True), preserve each source's
    currently bound viewer AppId so MVPreviewRequestControl.CheckIfAppAlreadyExistOnTop moves
    existing VS windows across slots instead of forcing conflicting HDMI re-sourcing.
    """
    assigned: Dict[str, str] = {}
    used_apps = set()

    if preserve_existing and monitor.source_to_viewer_app:
        for src in desired_slots:
            existing = monitor.source_to_viewer_app.get(src, "")
            if existing and existing not in used_apps:
                assigned[src] = existing
                used_apps.add(existing)

    result: List[str] = []
    for src in desired_slots:
        app_id = assigned.get(src)
        if not app_id:
            for candidate in DEFAULT_SUB_APP_POOL:
                if candidate not in used_apps:
                    app_id = candidate
                    used_apps.add(candidate)
                    break
            else:
                app_id = DEFAULT_SUB_APP_POOL[0]
        result.append(app_id)
    return tuple(result)


class MicroagentController:
    """Pure, deterministic state machine driving Ark Gen 2 layout & KVM reconciliation."""

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self._debounce: Dict[str, _SourceDebounceSlot] = {
            src: _SourceDebounceSlot() for src in config.sources
        }
        self._last_observed_sig: Optional[Tuple[object, ...]] = None
        self._expected_sig: Optional[Tuple[object, ...]] = None
        self._last_planned: Optional[Tuple[ReconciliationPlan, Tuple[object, ...]]] = None
        self._manual_override_until_ms: int = -1
        self._transition_timestamps_ms: Deque[int] = deque()
        self._consecutive_errors: int = 0
        self._circuit_tripped: bool = False
        self._circuit_reason: str = ""

    @property
    def circuit_tripped(self) -> bool:
        return self._circuit_tripped

    def commit_applied_plan(self, plan: ReconciliationPlan) -> None:
        """Record that a planned transition was actually applied (live or simulated closed-loop).

        Must NOT be called for unapplied dry-run shadow observations; doing so keeps
        dry-run shadow mode (Experiment E4) from tripping the rate circuit breaker or
        suppressing manual-override detection.
        """
        if plan.outcome != DecisionOutcome.APPLY or not plan.actions:
            return
        if self._last_planned is not None and self._last_planned[0] is plan:
            self._expected_sig = self._last_planned[1]
        self._transition_timestamps_ms.append(plan.timestamp_ms)

    def record_actuator_result(
        self,
        ok: bool,
        detail: str = "",
        applied_plan: Optional[ReconciliationPlan] = None,
    ) -> None:
        """Track actuator execution results for circuit breaking and expected-state tracking."""
        if ok:
            self._consecutive_errors = 0
            if applied_plan is not None:
                self.commit_applied_plan(applied_plan)
            return
        self._expected_sig = None
        self._consecutive_errors += 1
        if self._consecutive_errors >= self.config.max_consecutive_errors:
            self._circuit_tripped = True
            self._circuit_reason = (
                f"consecutive_actuator_errors={self._consecutive_errors}: {detail}"
            )

    def reset_circuit_breaker(self) -> None:
        self._consecutive_errors = 0
        self._circuit_tripped = False
        self._circuit_reason = ""
        self._transition_timestamps_ms.clear()

    def _update_debounce(
        self, timestamp_ms: int, timings: Dict[str, InputTiming]
    ) -> Tuple[Dict[str, ClassifiedTiming], bool, List[str]]:
        """Update per-source debounce state. Returns (effective_classifications, any_pending, warnings)."""
        warnings: List[str] = []
        any_pending = False
        effective: Dict[str, ClassifiedTiming] = {}

        for src in self.config.sources:
            slot = self._debounce[src]
            raw = timings.get(src)
            if raw is None:
                raw = InputTiming(source=src, signal_state=SignalState.NONE)
            classified = classify_timing(raw)

            if not classified.is_stable_candidate:
                # Hold previous committed timing while intermediate modeset is in flight.
                slot.pending = classified
                slot.pending_since_ms = timestamp_ms
                any_pending = True
                if slot.committed is not None:
                    effective[src] = slot.committed
                else:
                    effective[src] = classified
                warnings.append(f"{src}: holding during intermediate timing ({classified.reason})")
                continue

            if slot.committed is None:
                # First stable observation establishes baseline immediately at startup.
                slot.committed = classified
                slot.pending = None
                slot.pending_since_ms = timestamp_ms
                effective[src] = classified
                continue

            if _timing_key(classified) == _timing_key(slot.committed):
                slot.pending = None
                effective[src] = slot.committed
                continue

            # Candidate differs from committed timing -> require settle window.
            required_ms = (
                self.config.no_signal_debounce_ms
                if classified.aspect_class == AspectClass.NO_SIGNAL
                else self.config.debounce_ms
            )
            if slot.pending is None or _timing_key(slot.pending) != _timing_key(classified):
                slot.pending = classified
                slot.pending_since_ms = timestamp_ms

            elapsed = timestamp_ms - slot.pending_since_ms
            if elapsed >= required_ms:
                slot.committed = classified
                slot.pending = None
                effective[src] = slot.committed
            else:
                any_pending = True
                effective[src] = slot.committed
                warnings.append(
                    f"{src}: debouncing {classified.aspect_class.value} "
                    f"({elapsed}ms/{required_ms}ms)"
                )

        return effective, any_pending, warnings

    def _detect_manual_override(self, timestamp_ms: int, monitor: MonitorState) -> Optional[str]:
        """Detect external user changes (Ark Dial / remote / menu) and latch cooldown."""
        sig = monitor.signature()
        if self._last_observed_sig is None:
            self._last_observed_sig = sig
            return None

        if sig != self._last_observed_sig:
            # Did this change match the exact state our last committed plan expected?
            if self._expected_sig is not None and sig == self._expected_sig:
                self._expected_sig = None
            else:
                # External user change detected -> do not fight the user.
                self._manual_override_until_ms = (
                    timestamp_ms + self.config.manual_override_cooldown_ms
                )
                self._expected_sig = None
            self._last_observed_sig = sig

        if timestamp_ms < self._manual_override_until_ms:
            remaining = self._manual_override_until_ms - timestamp_ms
            return f"manual_override_cooldown ({remaining}ms remaining)"
        return None

    def _check_rate_circuit_breaker(self, timestamp_ms: int) -> Optional[str]:
        window_start = timestamp_ms - 60_000
        while self._transition_timestamps_ms and self._transition_timestamps_ms[0] < window_start:
            self._transition_timestamps_ms.popleft()
        if self._circuit_tripped:
            return f"circuit_breaker_tripped: {self._circuit_reason}"
        if len(self._transition_timestamps_ms) >= self.config.max_transitions_per_minute:
            self._circuit_tripped = True
            self._circuit_reason = (
                f"exceeded max_transitions_per_minute={self.config.max_transitions_per_minute}"
            )
            return f"circuit_breaker_tripped: {self._circuit_reason}"
        return None

    def _resolve_target_usb_upstream(
        self,
        target: TargetSpec,
        monitor: MonitorState,
        classifications: Dict[str, ClassifiedTiming],
        warnings: List[str],
    ) -> Optional[int]:
        """Resolve desired UsbPortUpstream (0=TIZEN, 1..4=HUB1..4) or None if keep/unavailable."""
        policy = target.kvm_usb_policy
        if policy == "keep":
            return None

        # Honor owner's manual USB Source Setup setting (USBHubControl.cs:126-130 IsUSBSourceSetupAuto).
        if monitor.usb_mapping is not None and not monitor.usb_mapping.auto_setup:
            warnings.append(
                "kvm_usb_skipped: usb_source_setup is manual (auto_setup=False); "
                "refusing to override owner USB port lock"
            )
            return None

        if policy == "tizen":
            return 0

        # BIOS/boot protection: if preserve_boot_kvm is set and current USB host is booting,
        # explicitly preserve its upstream index (even across a cold ExternalLaunch USB reset).
        if (
            target.preserve_boot_kvm
            and monitor.usb_mapping
            and monitor.usb_upstream_known
            and monitor.usb_upstream > 0
        ):
            for src, up_idx in monitor.usb_mapping.source_to_upstream.items():
                if up_idx == monitor.usb_upstream:
                    c = classifications.get(src)
                    if c and c.aspect_class == AspectClass.BIOS_OR_BOOT:
                        warnings.append(
                            f"preserve_boot_kvm: keeping USB upstream HUB{up_idx} on booting source {src}"
                        )
                        return up_idx

        desired_source: Optional[str] = None
        if policy.startswith("explicit:"):
            desired_source = policy.split(":", 1)[1]
        elif policy == "follow_focus":
            if target.mode == "single_input":
                desired_source = target.single_input_source
            else:
                focus_slot = target.focus_screen
                if focus_slot == "keep":
                    focus_slot = monitor.focused_screen or "Screen1"
                slot_idx = 0 if focus_slot == "Screen1" else 1
                if slot_idx < len(target.slots):
                    desired_source = target.slots[slot_idx]

        if not desired_source:
            return None

        if monitor.usb_mapping is None:
            warnings.append(f"kvm_usb_skipped: no UsbHubMapping observed for {desired_source}")
            return None

        if desired_source not in monitor.usb_mapping.pc_labeled_sources:
            warnings.append(
                f"kvm_usb_pc_label_warning: {desired_source} lacks 'PC' SourceName "
                f"(built-in USBHubControl.cs:118 requires SourceName.Contains('PC'))"
            )

        upstream = monitor.usb_mapping.resolve_upstream(desired_source)
        if upstream is None:
            warnings.append(
                f"kvm_usb_skipped: {desired_source} has no connected usb_upstreamN in usb_hubN_connection"
            )
            return None
        return upstream

    def _build_actions(
        self,
        target: TargetSpec,
        monitor: MonitorState,
        desired_usb: Optional[int],
        warnings: List[str],
    ) -> Tuple[List[PlannedAction], Tuple[object, ...]]:
        """Diff desired target vs observed MonitorState and emit exact Ark/Tizen actions."""
        actions: List[PlannedAction] = []

        desired_mv_on = target.mode == "multiview"
        desired_layout = target.layout_id if desired_mv_on else ""
        desired_slots = target.slots if desired_mv_on else ()
        desired_single = target.single_input_source if not desired_mv_on else ""

        if desired_mv_on:
            desired_focus = (
                monitor.focused_screen or "Screen1"
                if target.focus_screen == "keep"
                else target.focus_screen
            )
        else:
            desired_focus = ""

        # Track the USB mux state after layout actions run, accounting for MSView MouseControl resets.
        post_layout_usb: Optional[int] = (
            monitor.usb_upstream if monitor.usb_upstream_known else None
        )

        # --- Problem (a): Layout & source slot reconciliation ---
        if not desired_mv_on:
            if monitor.multiview_on:
                actions.append(
                    PlannedAction(
                        category="layout",
                        action_type="exit_multiview",
                        entry_point="AppControl com.samsung.tv.multiscreen TerminateBy=microagent (NUIApp.cs:217-220)",
                        verified_live=False,
                        parameters={"reason": "microagent_single_input"},
                        dry_run_command=(
                            "/usr/bin/app_launcher -f com.samsung.tv.multiscreen -u 5001 "
                            "TerminateBy microagent"
                        ),
                    )
                )
                # MouseControl.cs:153-160 calls UnSetUsbPortUpstream() on Terminate from Control Mode.
                if monitor.control_mode_active:
                    post_layout_usb = 0
            if desired_single and (monitor.multiview_on or monitor.single_input_source != desired_single):
                actions.append(
                    PlannedAction(
                        category="layout",
                        action_type="set_single_source",
                        entry_point="Tizen.TV.Service.SourceList.SourceList.ChangeSource / ISourceControl.SetSource",
                        verified_live=False,
                        parameters={"source": desired_single},
                        dry_run_command=f"# Tizen.TV.Service.SourceList.ChangeSource({desired_single})",
                    )
                )
        else:
            # Multi View desired
            if not monitor.multiview_on:
                viewer_apps = _resolve_viewer_app_ids(
                    desired_slots, monitor, preserve_existing=False
                )
                app_list = []
                for idx, (src, app_id) in enumerate(zip(desired_slots, viewer_apps)):
                    app_list.append(
                        {
                            "zone_pos": f"Screen{idx + 1}",
                            "app_id": app_id,
                            "source_info": {"change_source": src},
                        }
                    )
                launch_payload = {
                    "launchby": "MICROAGENT",
                    "style": desired_layout,
                    "initialFocus": desired_focus if desired_focus in ("Screen1", "Screen2") else "Screen1",
                    "app_list": app_list,
                }
                payload_str = json.dumps(launch_payload, separators=(",", ":"))
                actions.append(
                    PlannedAction(
                        category="layout",
                        action_type="external_launch",
                        entry_point="AppControl com.samsung.tv.multiscreen LaunchBy=ExternalLaunch (ExternalRequestControl.cs:97-189)",
                        verified_live=False,
                        parameters={"launch_data": launch_payload},
                        dry_run_command=(
                            "/usr/bin/app_launcher -f com.samsung.tv.multiscreen -u 5001 "
                            f"LaunchBy ExternalLaunch LaunchData '{payload_str}'"
                        ),
                    )
                )
                # MouseControl.cs:198-204 calls UnSetUsbPortUpstream() on RequestReason.Init (0).
                post_layout_usb = 0
            else:
                layout_or_slots_changed = (
                    monitor.layout_id != desired_layout or monitor.slots != desired_slots
                )
                if layout_or_slots_changed:
                    # Preserve each source's existing tv-viewer-subN AppId on swap so
                    # MVPreviewRequestControl.CheckIfAppAlreadyExistOnTop relocates VS windows
                    # cleanly instead of forcing conflicting HDMI re-sourcing.
                    viewer_apps = _resolve_viewer_app_ids(
                        desired_slots, monitor, preserve_existing=True
                    )
                    preset_entry = {
                        "name": self.config.saved_preview_name,
                        "LayoutId": desired_layout,
                        "RotationLayoutId": "",
                        "style": 1,
                        "RotationStyle": 0,
                        "mledStyle": 0,
                        "isVerticalState": False,
                        "isUsingRotationLayoutId": False,
                        "isSoundDistributionEnabled": False,
                        "applist": [
                            {
                                "appid": app_id,
                                "appname": "PC",
                                "storeid": "",
                                "iconurl": "/usr/apps/com.samsung.tv.theme-resource/shared/res/VD_ICONS/i_icon_device_m_pc.svg",
                                "sourcetype": src,
                                "serviceid": "",
                                "major": "",
                                "minor": "",
                                "sourcecategory": "",
                                "editname": "PC",
                                "detectname": "",
                                "launchParam": {},
                            }
                            for src, app_id in zip(desired_slots, viewer_apps)
                        ],
                        "sdinfolist": [],
                    }
                    idx_str = json.dumps({"index": str(self.config.saved_preview_index)}, separators=(",", ":"))
                    actions.append(
                        PlannedAction(
                            category="layout",
                            action_type="saved_preview_relaunch",
                            entry_point=(
                                "Write mmosavefile dedicated slot + AppControl launchstyle=eden LaunchBy=SavedPreview "
                                "(NUIApp.cs:335-345 -> MVPreviewRequestControl.cs:146,318-352 -> SaveDataManager.LoadFromFile)"
                            ),
                            verified_live=False,
                            parameters={
                                "launchstyle": "eden",
                                "saved_preview_index": self.config.saved_preview_index,
                                "preset_entry": preset_entry,
                            },
                            dry_run_command=(
                                f"# update mmosavefile[{self.config.saved_preview_index}] "
                                f"(dedicated slot '{self.config.saved_preview_name}') -> {desired_layout} {list(desired_slots)}; "
                                "/usr/bin/app_launcher -f com.samsung.tv.multiscreen -u 5001 "
                                f"launchstyle eden LaunchBy SavedPreview LaunchData '{idx_str}'"
                            ),
                        )
                    )

                # Focus change via stock ExternalRequest=ChangeFocus (UI/audio focus ONLY; never switches USB).
                # Note: SavedPreview relaunch sets InitialFocus=Screen1 (MVPreviewRequestControl.cs:348).
                post_relaunch_focus = "Screen1" if layout_or_slots_changed else monitor.focused_screen
                if desired_focus and desired_focus != post_relaunch_focus:
                    req_json = json.dumps({"ScreenPosition": desired_focus}, separators=(",", ":"))
                    actions.append(
                        PlannedAction(
                            category="kvm",
                            action_type="change_focus",
                            entry_point="AppControl com.samsung.tv.multiscreen ExternalRequest=ChangeFocus (ExternalRequestControl.cs:357-407)",
                            verified_live=False,
                            parameters={"ScreenPosition": desired_focus},
                            dry_run_command=(
                                "/usr/bin/app_launcher -f com.samsung.tv.multiscreen -u 5001 "
                                f"ExternalRequest ChangeFocus RequestData '{req_json}'"
                            ),
                        )
                    )

        # --- Problem (b): Hardware USB hub upstream reconciliation ---
        expected_usb_sig: int = post_layout_usb if post_layout_usb is not None else -1
        if desired_usb is not None and desired_usb != post_layout_usb:
            expected_usb_sig = desired_usb
            actions.append(
                PlannedAction(
                    category="kvm",
                    action_type="set_usb_source",
                    entry_point=(
                        "Tizen.TV.System.Manager.UsbDevice.SetUsbSource -> "
                        "libcapi-system-usbdevice.so -> D-Bus org.tizen.system.storage "
                        "/Org/Tizen/System/Storage/Block/Manager "
                        "org.tizen.system.storage.BlockManager.UsbDeviceSetUsbSource"
                    ),
                    verified_live=False,
                    parameters={"usb_port_upstream": desired_usb},
                    dry_run_command=(
                        "dbus-send --system --print-reply --dest=org.tizen.system.storage "
                        "/Org/Tizen/System/Storage/Block/Manager "
                        f"org.tizen.system.storage.BlockManager.UsbDeviceSetUsbSource int32:{desired_usb}"
                    ),
                )
            )
            warnings.append(
                "kvm_c4_advisory: direct UsbDeviceSetUsbSource is unproven live (E1/E3), "
                "write-only (no managed GetUsbSource readback), and may desync with MSView "
                "Control Mode or be overwritten on Control transitions/suspend wake"
            )

        expected_sig = (
            desired_mv_on,
            desired_layout,
            desired_slots,
            desired_focus,
            desired_single,
            expected_usb_sig,
        )
        return actions, expected_sig

    def step(
        self,
        timestamp_ms: int,
        timings: Dict[str, InputTiming],
        monitor: MonitorState,
        popup_or_osd_active: bool = False,
    ) -> ReconciliationPlan:
        """Evaluate one observation tick and produce a deterministic ReconciliationPlan."""
        classifications, any_pending, warnings = self._update_debounce(timestamp_ms, timings)

        # Guard 1: Manual override detection MUST run every tick to track user actions accurately.
        override_msg = self._detect_manual_override(timestamp_ms, monitor)

        # Guard 2: All configured PCs settled at NO_SIGNAL -> never touch monitor (allow Ark 10s DPMS).
        if (
            all(c.aspect_class == AspectClass.NO_SIGNAL for c in classifications.values())
            and not any_pending
        ):
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.SUPPRESSED_ALL_NO_SIGNAL,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={
                    s: ScalerFillStatus.UNCHANGED_NO_SIGNAL for s in classifications
                },
                warnings=tuple(warnings),
                reason="all_sources_no_signal_allow_dpms",
            )

        # Guard 3: Pending debounce / transient modeset (including wake from all-no-signal).
        if any_pending:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.DEBOUNCING,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings),
                reason="waiting_for_timing_settle",
            )

        # Guard 4: Manual override cooldown.
        if override_msg is not None:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings),
                reason=override_msg,
            )

        # Guard 5: Active Control Mode or OSD/popup protection (Muse finding + MouseControl guard).
        if self.config.respect_active_control_mode and monitor.control_mode_active:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.SUPPRESSED_CONTROL_MODE,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings),
                reason="active_control_mode_protected",
            )

        if self.config.respect_popup_or_osd and popup_or_osd_active:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings),
                reason="popup_or_osd_active_protected",
            )

        # Guard 6: Circuit breaker.
        cb_msg = self._check_rate_circuit_breaker(timestamp_ms)
        if cb_msg is not None:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings + [cb_msg]),
                reason=cb_msg,
            )

        # Evaluate priority-ordered rules.
        matched = evaluate_rules(self.config, classifications)
        if matched is None:
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.NO_RULE_MATCHED,
                matched_rule_id=None,
                classifications=classifications,
                target=None,
                actions=(),
                scaler_fill_by_source={},
                warnings=tuple(warnings),
                reason="no_rule_matched",
            )

        target = matched.target
        scaler_fill = evaluate_scaler_fill_status(
            classifications, target, monitor.stacked_overlay_active
        )
        for src, status in scaler_fill.items():
            if status == ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9:
                warnings.append(
                    f"scaler_clamp_advisory: {src} ({classifications[src].timing.width}x"
                    f"{classifications[src].timing.height}) moved into PBP slot '{target.layout_id}', "
                    "but dual-PBP tvvideosink-area remains clamped to 16:9 (Problem c unsolved)"
                )

        desired_usb = self._resolve_target_usb_upstream(target, monitor, classifications, warnings)
        actions, expected_sig = self._build_actions(target, monitor, desired_usb, warnings)

        if not actions:
            self._last_planned = None
            return ReconciliationPlan(
                timestamp_ms=timestamp_ms,
                outcome=DecisionOutcome.NO_OP_ALREADY_RECONCILED,
                matched_rule_id=matched.rule_id,
                classifications=classifications,
                target=target,
                actions=(),
                scaler_fill_by_source=scaler_fill,
                warnings=tuple(warnings),
                reason="already_reconciled",
            )

        if not self.config.armed:
            warnings.append("dry_run_only: config.armed=false (no live commands executed)")

        plan = ReconciliationPlan(
            timestamp_ms=timestamp_ms,
            outcome=DecisionOutcome.APPLY,
            matched_rule_id=matched.rule_id,
            classifications=classifications,
            target=target,
            actions=tuple(actions),
            scaler_fill_by_source=scaler_fill,
            warnings=tuple(warnings),
            reason=f"rule={matched.rule_id}",
        )
        # Defer setting _expected_sig & _transition_timestamps_ms until commit_applied_plan()
        # so unapplied dry-run shadow loops never trip the rate breaker or hide manual overrides.
        self._last_planned = (plan, expected_sig)
        return plan
