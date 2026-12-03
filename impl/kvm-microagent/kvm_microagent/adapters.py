"""Isolated monitor observer/actuator interfaces, real Ark Gen 2 vconf parser, and dry-run recorder.

SAFETY INVARIANT:
This module contains ZERO subprocess calls, ZERO network/SDB calls, and ZERO D-Bus calls.
Live monitor execution is deliberately absent until supervised experiments E1-E3 pass.
"""

from __future__ import annotations

import abc
import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

from .models import InputTiming, MonitorState, PlannedAction, ReconciliationPlan, UsbHubMapping

# Exact source bit order from decompiled/MSView/MSView.Controls.Mouse/USBHubControl.cs:25
ARK_USB_HUB_SOURCE_ORDER = ("HDMI1", "HDMI2", "HDMI3", "HDMI4", "DisplayPort")
_SCREEN_POS_RE = re.compile(r"Screen(\d+)$")
_SUB_APP_RE = re.compile(r"org\.tizen\.tv-viewer-sub(\d+)$")


def _screen_pos_sort_key(pos: str) -> Tuple[int, str]:
    m = _SCREEN_POS_RE.search(pos)
    return (int(m.group(1)), pos) if m else (999, pos)


def _extract_sub_id_from_app_id(app_id: str) -> Optional[int]:
    m = _SUB_APP_RE.match(app_id)
    return int(m.group(1)) if m else None


class MonitorObserver(abc.ABC):
    """Read-only sensor contract for observing Ark Gen 2 state and per-source timings."""

    @abc.abstractmethod
    def read_monitor_state(self) -> MonitorState:
        """Read current Multi View state, slot assignment, focus, and USB hub mapping."""

    @abc.abstractmethod
    def read_input_timings(self) -> Dict[str, InputTiming]:
        """Read per-source active resolution, refresh, and signal state."""


class MonitorActuator(abc.ABC):
    """Actuator contract for applying planned layout and KVM actions."""

    @abc.abstractmethod
    def execute(self, plan: ReconciliationPlan, armed: bool) -> bool:
        """Execute (or dry-run record) planned actions. Returns True on success."""


def _parse_usb_hub_mapping_with_meta(
    vconf_values: Mapping[str, object],
) -> Tuple[UsbHubMapping, bool]:
    """Parse USB hub vconf settings and return (mapping, saw_explicit_pcmode_keys)."""
    setup_val = int(
        vconf_values.get(
            "db/menu/connection/external_device_manager/usb_source_setup", 0
        )
    )
    auto_setup = setup_val == 0

    connected: List[int] = []
    source_to_upstream: Dict[str, int] = {}

    for hub_idx in range(1, 5):
        up_flag = int(vconf_values.get(f"memory/sysman/usb_upstream{hub_idx}", 0))
        if up_flag != 0:
            connected.append(hub_idx)
        mask = int(vconf_values.get(f"db/smartmonitor/menu/usb_hub{hub_idx}_connection", 0))
        # Mirror USBHubControl.cs:50-71: first matching connected hub wins for IsGameScreenMonitor.
        if up_flag == 0:
            continue
        for bit_idx, source_name in enumerate(ARK_USB_HUB_SOURCE_ORDER):
            if (mask >> bit_idx) & 1:
                source_to_upstream.setdefault(source_name, hub_idx)

    pc_labeled: List[str] = []
    pcmode_map = {
        "db/source-list/dp1-pcmode": "DisplayPort",
        "db/source-list/hdmi1-pcmode": "HDMI1",
        "db/source-list/hdmi2-pcmode": "HDMI2",
        "db/source-list/hdmi3-pcmode": "HDMI3",
        "db/source-list/hdmi4-pcmode": "HDMI4",
    }
    saw_pcmode = False
    for key, src_name in pcmode_map.items():
        if key in vconf_values:
            saw_pcmode = True
            if int(vconf_values[key]) != 0:
                pc_labeled.append(src_name)
    if not saw_pcmode:
        pc_labeled = list(source_to_upstream.keys())

    return (
        UsbHubMapping(
            auto_setup=auto_setup,
            source_to_upstream=source_to_upstream,
            connected_upstreams=tuple(connected),
            pc_labeled_sources=tuple(pc_labeled),
        ),
        saw_pcmode,
    )


def parse_usb_hub_mapping(vconf_values: Mapping[str, object]) -> UsbHubMapping:
    """Parse real Ark Gen 2 vconf USB hub settings matching USBHubControl.cs:21-83.

    Expected keys (observed live in sessions/recon-05.out):
    - db/menu/connection/external_device_manager/usb_source_setup (0 = Auto)
    - db/smartmonitor/menu/usb_hub{1..4}_connection (bitmask over HDMI1..HDMI4, DisplayPort)
    - memory/sysman/usb_upstream{1..4} (0 = disconnected, 1 = connected)
    """
    mapping, _ = _parse_usb_hub_mapping_with_meta(vconf_values)
    return mapping


def parse_ark_vconf_snapshot(
    vconf_values: Mapping[str, object],
    *,
    focused_screen_hint: str = "Screen1",
    usb_upstream_hint: Optional[int] = None,
    stacked_overlay_active: bool = False,
) -> MonitorState:
    """Parse real Ark Gen 2 memory/multiscreen/* and USB vconf values into MonitorState.

    Tested directly against live payloads captured in sessions/diag-win-5.out,
    sessions/diag-uw-1.out, and sessions/recon-05.out.

    Primary-code caveats reflected here:
    - MVInfoController.cs:93 clears memory/multiscreen/info.focused_appid to "" while
      mode=="on" (it is only populated on SetInfoVconfOff), so live focused pane requires
      Tizen.TV.Multiview.MultiviewAPI.GetFocusedAppid (unproven live; E1) or a caller hint.
    - Tizen.TV.System.Manager.UsbDevice.SetUsbSource is write-only from managed code, so
      usb_upstream_known is False unless usb_upstream_hint is explicitly supplied.
    """
    info_raw = str(vconf_values.get("memory/multiscreen/info", "") or "")
    multiview_on = False
    if info_raw:
        try:
            info_obj = json.loads(info_raw)
            multiview_on = str(info_obj.get("mode", "off")).lower() == "on"
        except json.JSONDecodeError:
            multiview_on = False

    state_raw = str(vconf_values.get("memory/multiscreen/state", "") or "")
    control_mode = False
    if state_raw:
        try:
            state_obj = json.loads(state_raw)
            end_style = str((state_obj.get("end") or {}).get("style", ""))
            # PAM_FN is the legacy style tag for L_CONTROL_SCREEN*_L (MVLayoutControl.json)
            control_mode = end_style == "PAM_FN" or "CONTROL" in end_style.upper()
        except json.JSONDecodeError:
            control_mode = False

    layout_id = ""
    slots: List[str] = []
    slot_viewer_apps: List[str] = []
    source_to_viewer_app: Dict[str, str] = {}
    source_to_sub_id: Dict[str, int] = {}
    observed_source_pc_flags: Dict[str, bool] = {}

    topapp_raw = str(vconf_values.get("memory/multiscreen/topapplist", "") or "")
    if topapp_raw:
        try:
            top_obj = json.loads(topapp_raw)
            layout_id = str(top_obj.get("state", ""))
            if "CONTROL" in layout_id.upper():
                control_mode = True
            entries = sorted(
                top_obj.get("topapplist", []),
                key=lambda item: _screen_pos_sort_key(str(item.get("ScreenPosition", ""))),
            )
            for item in entries:
                stype = str(item.get("SourceType", ""))
                sname = str(item.get("SourceName", ""))
                app_id = str(item.get("AppId", ""))
                # Preserve positional alignment across Screen1..ScreenN even if a slot holds
                # a non-source app (SourceType == "").
                slots.append(stype)
                slot_viewer_apps.append(app_id)
                if stype:
                    if app_id:
                        source_to_viewer_app[stype] = app_id
                        sub_id = _extract_sub_id_from_app_id(app_id)
                        if sub_id is not None:
                            source_to_sub_id[stype] = sub_id
                    observed_source_pc_flags[stype] = "PC" in sname
        except json.JSONDecodeError:
            pass

    # Parse memory/multiscreen/current_configuration for authoritative TVS RscID / subId mapping.
    cur_cfg_raw = str(vconf_values.get("memory/multiscreen/current_configuration", "") or "")
    if cur_cfg_raw:
        try:
            cfg_obj = json.loads(cur_cfg_raw)
            cfg_entries = sorted(
                cfg_obj.get("AppInfoList", []),
                key=lambda item: _screen_pos_sort_key(str(item.get("ScreenPosition", ""))),
            )
            for item in cfg_entries:
                src_info = item.get("SourceInfo") or {}
                stype = str(src_info.get("SourceType", ""))
                sname = str(src_info.get("SourceName", ""))
                app_id = str(item.get("AppID", ""))
                rsc_id = item.get("RscID")
                if stype:
                    if app_id and stype not in source_to_viewer_app:
                        source_to_viewer_app[stype] = app_id
                    if isinstance(rsc_id, int) and rsc_id > 0:
                        source_to_sub_id[stype] = rsc_id
                    elif app_id and stype not in source_to_sub_id:
                        sub_id = _extract_sub_id_from_app_id(app_id)
                        if sub_id is not None:
                            source_to_sub_id[stype] = sub_id
                    if stype not in observed_source_pc_flags and sname:
                        observed_source_pc_flags[stype] = "PC" in sname
            if not slots and cfg_entries:
                for item in cfg_entries:
                    src_info = item.get("SourceInfo") or {}
                    slots.append(str(src_info.get("SourceType", "")))
                    slot_viewer_apps.append(str(item.get("AppID", "")))
        except json.JSONDecodeError:
            pass

    single_source = ""
    cur_src_raw = str(vconf_values.get("memory/eden/source/current_source", "") or "")
    if cur_src_raw:
        try:
            uuid = str(json.loads(cur_src_raw).get("uuid", ""))
            uuid_map = {
                "SOURCE_TYPE_DISPLAY_PORT": "DisplayPort",
                "SOURCE_TYPE_HDMI1": "HDMI1",
                "SOURCE_TYPE_HDMI2": "HDMI2",
                "SOURCE_TYPE_HDMI3": "HDMI3",
                "SOURCE_TYPE_HDMI4": "HDMI4",
            }
            single_source = uuid_map.get(uuid, uuid)
        except json.JSONDecodeError:
            pass

    usb_mapping, saw_explicit_pcmode = _parse_usb_hub_mapping_with_meta(vconf_values)
    if observed_source_pc_flags:
        # USBHubControl.cs:118 checks CurTopApp.SourceName.Contains("PC").
        # For any source observed in topapplist/current_configuration, SourceName is authoritative
        # (do not keep fallback-assumed sources whose observed SourceName lacks "PC").
        base_pc = (
            [s for s in usb_mapping.pc_labeled_sources if s not in observed_source_pc_flags]
            if saw_explicit_pcmode
            else []
        )
        observed_pc = [src for src, is_pc in observed_source_pc_flags.items() if is_pc]
        merged_pc = tuple(dict.fromkeys(base_pc + observed_pc))
        usb_mapping = UsbHubMapping(
            auto_setup=usb_mapping.auto_setup,
            source_to_upstream=usb_mapping.source_to_upstream,
            connected_upstreams=usb_mapping.connected_upstreams,
            pc_labeled_sources=merged_pc,
        )

    return MonitorState(
        multiview_on=multiview_on,
        layout_id=layout_id if multiview_on else "",
        slots=tuple(slots) if multiview_on else (),
        focused_screen=focused_screen_hint if multiview_on else "",
        control_mode_active=control_mode if multiview_on else False,
        single_input_source="" if multiview_on else single_source,
        usb_upstream=usb_upstream_hint if usb_upstream_hint is not None else 0,
        usb_upstream_known=usb_upstream_hint is not None,
        stacked_overlay_active=stacked_overlay_active,
        usb_mapping=usb_mapping,
        slot_viewer_apps=tuple(slot_viewer_apps) if multiview_on else (),
        source_to_viewer_app=source_to_viewer_app if multiview_on else {},
        source_to_sub_id=source_to_sub_id if multiview_on else {},
    )


@dataclass
class DryRunArkActuator(MonitorActuator):
    """Strictly dry-run actuator: records planned Tizen commands without touching any device."""

    recorded_plans: List[ReconciliationPlan] = field(default_factory=list)
    recorded_actions: List[PlannedAction] = field(default_factory=list)

    def execute(self, plan: ReconciliationPlan, armed: bool) -> bool:
        if armed:
            raise RuntimeError(
                "Live actuation is disabled in this offline prototype. "
                "Complete supervised experiments E1-E3 before adding a live monitor actuator."
            )
        self.recorded_plans.append(plan)
        self.recorded_actions.extend(plan.actions)
        return True
