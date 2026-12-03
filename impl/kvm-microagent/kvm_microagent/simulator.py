"""Offline trace simulator exercising the microagent core against synthetic or recorded events."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .adapters import DryRunArkActuator, parse_usb_hub_mapping
from .controller import DEFAULT_SUB_APP_POOL, MicroagentController
from .models import (
    DecisionOutcome,
    InputTiming,
    MonitorState,
    ReconciliationPlan,
    SignalState,
)
from .rules import AgentConfig

_SUB_APP_RE = re.compile(r"org\.tizen\.tv-viewer-sub(\d+)$")


@dataclass(frozen=True)
class SimulationFrameResult:
    step_index: int
    label: str
    plan: ReconciliationPlan
    monitor_before: MonitorState
    monitor_after: MonitorState


def _parse_timing(source: str, raw: Dict[str, Any]) -> InputTiming:
    return InputTiming(
        source=source,
        signal_state=SignalState(str(raw.get("signal_state", "signal_ok"))),
        width=int(raw.get("width", 0)),
        height=int(raw.get("height", 0)),
        refresh_hz=int(raw.get("refresh_hz", 0)),
        sync_lock=bool(raw.get("sync_lock", True)),
        interlaced=bool(raw.get("interlaced", False)),
        sub_id=raw.get("sub_id"),
    )


def _sub_id_from_app_id(app_id: str) -> Optional[int]:
    m = _SUB_APP_RE.match(app_id)
    return int(m.group(1)) if m else None


def _parse_initial_focus(val: Any) -> str:
    if isinstance(val, str) and val in ("Screen1", "Screen2"):
        return val
    try:
        return "Screen1" if int(val) == 1 else "Screen2"
    except (TypeError, ValueError):
        return "Screen1"


def _apply_simulated_actions(state: MonitorState, plan: ReconciliationPlan) -> MonitorState:
    """Advance simulated MonitorState as if planned actions succeeded on the Ark."""
    if plan.outcome != DecisionOutcome.APPLY or not plan.actions:
        return state

    mv_on = state.multiview_on
    layout_id = state.layout_id
    slots = state.slots
    focused = state.focused_screen
    control_mode = state.control_mode_active
    single_src = state.single_input_source
    usb_up = state.usb_upstream
    usb_known = state.usb_upstream_known
    slot_viewer_apps = state.slot_viewer_apps
    source_to_viewer_app = dict(state.source_to_viewer_app)
    source_to_sub_id = dict(state.source_to_sub_id)

    for act in plan.actions:
        if act.action_type == "exit_multiview":
            if control_mode:
                # MouseControl.cs:153-160 calls UnSetUsbPortUpstream() on Terminate from Control Mode.
                usb_up = 0
                usb_known = True
            mv_on = False
            layout_id = ""
            slots = ()
            focused = ""
            control_mode = False
            slot_viewer_apps = ()
            source_to_viewer_app = {}
            source_to_sub_id = {}
        elif act.action_type == "set_single_source":
            single_src = str(act.parameters["source"])
        elif act.action_type == "external_launch":
            ld = act.parameters["launch_data"]
            assert isinstance(ld, dict)
            mv_on = True
            layout_id = str(ld["style"])
            slots = tuple(
                str(item["source_info"]["change_source"]) for item in ld["app_list"]
            )
            slot_viewer_apps = tuple(str(item.get("app_id", "")) for item in ld["app_list"])
            source_to_viewer_app = {
                src: app for src, app in zip(slots, slot_viewer_apps) if src and app
            }
            source_to_sub_id = {
                src: sid
                for src, app in source_to_viewer_app.items()
                for sid in [_sub_id_from_app_id(app)]
                if sid is not None
            }
            focused = _parse_initial_focus(ld.get("initialFocus", "Screen1"))
            single_src = ""
            control_mode = False
            # MouseControl.cs:198-204 calls UnSetUsbPortUpstream() on RequestReason.Init (0).
            usb_up = 0
            usb_known = True
        elif act.action_type == "saved_preview_relaunch":
            entry = act.parameters["preset_entry"]
            assert isinstance(entry, dict)
            mv_on = True
            layout_id = str(entry["LayoutId"])
            slots = tuple(str(item["sourcetype"]) for item in entry["applist"])
            slot_viewer_apps = tuple(str(item.get("appid", "")) for item in entry["applist"])
            source_to_viewer_app = {
                src: app for src, app in zip(slots, slot_viewer_apps) if src and app
            }
            source_to_sub_id = {
                src: sid
                for src, app in source_to_viewer_app.items()
                for sid in [_sub_id_from_app_id(app)]
                if sid is not None
            }
            focused = "Screen1"
            control_mode = False
        elif act.action_type == "change_focus":
            focused = str(act.parameters["ScreenPosition"])
            control_mode = False
        elif act.action_type == "set_usb_source":
            usb_up = int(act.parameters["usb_port_upstream"])
            usb_known = True

    return MonitorState(
        multiview_on=mv_on,
        layout_id=layout_id,
        slots=slots,
        focused_screen=focused,
        control_mode_active=control_mode,
        single_input_source=single_src,
        usb_upstream=usb_up,
        usb_upstream_known=usb_known,
        stacked_overlay_active=state.stacked_overlay_active,
        usb_mapping=state.usb_mapping,
        slot_viewer_apps=slot_viewer_apps,
        source_to_viewer_app=source_to_viewer_app,
        source_to_sub_id=source_to_sub_id,
    )


def run_trace(
    config: AgentConfig,
    trace_data: Dict[str, Any],
    *,
    simulate_state_updates: bool = True,
) -> List[SimulationFrameResult]:
    """Run a full JSON event trace through MicroagentController and DryRunArkActuator."""
    init = trace_data["initial_monitor_state"]
    usb_vconf = init.get("usb_vconf", {})
    usb_mapping = parse_usb_hub_mapping(usb_vconf) if usb_vconf else None

    init_mv_on = bool(init.get("multiview_on", True))
    init_slots = tuple(str(s) for s in init.get("slots", config.sources)) if init_mv_on else ()
    init_apps = tuple(
        str(a)
        for a in init.get(
            "slot_viewer_apps",
            [DEFAULT_SUB_APP_POOL[i] for i in range(len(init_slots)) if i < len(DEFAULT_SUB_APP_POOL)],
        )
    ) if init_mv_on else ()
    init_src_to_app = {src: app for src, app in zip(init_slots, init_apps) if src and app}
    init_src_to_sub = {
        src: sid
        for src, app in init_src_to_app.items()
        for sid in [_sub_id_from_app_id(app)]
        if sid is not None
    }

    monitor = MonitorState(
        multiview_on=init_mv_on,
        layout_id=str(init.get("layout_id", "L_Screen2_DEFAULT_LL")) if init_mv_on else "",
        slots=init_slots,
        focused_screen=str(init.get("focused_screen", "Screen1")) if init_mv_on else "",
        control_mode_active=bool(init.get("control_mode_active", False)),
        single_input_source=str(init.get("single_input_source", "")),
        usb_upstream=int(init.get("usb_upstream", 0)),
        usb_upstream_known=bool(init.get("usb_upstream_known", True)),
        stacked_overlay_active=bool(init.get("stacked_overlay_active", False)),
        usb_mapping=usb_mapping,
        slot_viewer_apps=init_apps,
        source_to_viewer_app=init_src_to_app,
        source_to_sub_id=init_src_to_sub,
    )

    controller = MicroagentController(config)
    actuator = DryRunArkActuator()
    results: List[SimulationFrameResult] = []

    for idx, frame in enumerate(trace_data.get("events", [])):
        ts_ms = int(frame["timestamp_ms"])
        label = str(frame.get("label", f"step-{idx}"))

        # Apply any external user/monitor mutation injected in the trace before controller ticks.
        ext: Optional[Dict[str, Any]] = frame.get("monitor_override")
        if ext:
            new_mv_on = bool(ext.get("multiview_on", monitor.multiview_on))
            new_slots = tuple(ext["slots"]) if "slots" in ext else monitor.slots
            new_apps = (
                tuple(ext["slot_viewer_apps"])
                if "slot_viewer_apps" in ext
                else monitor.slot_viewer_apps
            )
            monitor = MonitorState(
                multiview_on=new_mv_on,
                layout_id=str(ext.get("layout_id", monitor.layout_id)),
                slots=new_slots if new_mv_on else (),
                focused_screen=str(ext.get("focused_screen", monitor.focused_screen)),
                control_mode_active=bool(
                    ext.get("control_mode_active", monitor.control_mode_active)
                ),
                single_input_source=str(
                    ext.get("single_input_source", monitor.single_input_source)
                ),
                usb_upstream=int(ext.get("usb_upstream", monitor.usb_upstream)),
                usb_upstream_known=bool(
                    ext.get("usb_upstream_known", monitor.usb_upstream_known)
                ),
                stacked_overlay_active=bool(
                    ext.get("stacked_overlay_active", monitor.stacked_overlay_active)
                ),
                usb_mapping=monitor.usb_mapping,
                slot_viewer_apps=new_apps if new_mv_on else (),
                source_to_viewer_app=(
                    dict(monitor.source_to_viewer_app) if new_mv_on else {}
                ),
                source_to_sub_id=(
                    dict(monitor.source_to_sub_id) if new_mv_on else {}
                ),
            )

        timings = {
            src: _parse_timing(src, tdata)
            for src, tdata in frame.get("timings", {}).items()
        }
        popup_active = bool(frame.get("popup_or_osd_active", False))

        before = monitor
        plan = controller.step(ts_ms, timings, before, popup_or_osd_active=popup_active)
        if plan.outcome == DecisionOutcome.APPLY:
            # Pass config.armed through so DryRunArkActuator always enforces its armed=True refusal.
            actuator.execute(plan, armed=config.armed)
            if simulate_state_updates:
                monitor = _apply_simulated_actions(before, plan)
                controller.commit_applied_plan(plan)

        results.append(
            SimulationFrameResult(
                step_index=idx,
                label=label,
                plan=plan,
                monitor_before=before,
                monitor_after=monitor,
            )
        )

    return results


def load_trace(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
