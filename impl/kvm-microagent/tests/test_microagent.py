"""Deterministic unit & safety-invariant tests for the Ark Gen 2 KVM / Multi View microagent."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from kvm_microagent.adapters import (
    DryRunArkActuator,
    parse_ark_vconf_snapshot,
    parse_usb_hub_mapping,
)
from kvm_microagent.classifier import classify_timing
from kvm_microagent.controller import MicroagentController
from kvm_microagent.models import (
    AspectClass,
    DecisionOutcome,
    InputTiming,
    MonitorState,
    ScalerFillStatus,
    SignalState,
    UsbHubMapping,
)
from kvm_microagent.rules import load_config, load_config_dict
from kvm_microagent.simulator import load_trace, run_trace

ROOT = Path(__file__).resolve().parent.parent
STACKED_CFG = ROOT / "configs" / "dual-pc-stacked-and-pip.example.json"
STOCK_CFG = ROOT / "configs" / "stock-only-no-overlay.example.json"
LIFECYCLE_TRACE = ROOT / "traces" / "dual-pc-lifecycle.trace.json"


def _real_ark_usb_mapping(*, auto_setup: bool = True) -> UsbHubMapping:
    """Exact USB mapping observed live on this Ark Gen 2 in sessions/recon-05.out."""
    return parse_usb_hub_mapping(
        {
            "db/menu/connection/external_device_manager/usb_source_setup": 0 if auto_setup else 1,
            "db/smartmonitor/menu/usb_hub1_connection": 20,  # HDMI3 (bit 2) | DisplayPort (bit 4)
            "db/smartmonitor/menu/usb_hub2_connection": 1,   # HDMI1 (bit 0)
            "db/smartmonitor/menu/usb_hub3_connection": 2,   # HDMI2 (bit 1)
            "db/smartmonitor/menu/usb_hub4_connection": 0,
            "memory/sysman/usb_upstream1": 1,
            "memory/sysman/usb_upstream2": 0,
            "memory/sysman/usb_upstream3": 1,
            "memory/sysman/usb_upstream4": 0,
            "db/source-list/dp1-pcmode": 1,
            "db/source-list/hdmi2-pcmode": 1,
        }
    )


class TestTimingClassifier(unittest.TestCase):
    def test_canonical_resolutions(self) -> None:
        cases = [
            ((3840, 1080, 120), AspectClass.ULTRAWIDE_32_9),
            ((1920, 540, 120), AspectClass.ULTRAWIDE_32_9_HALF),
            ((2560, 1080, 60), AspectClass.ULTRAWIDE_21_9),
            ((3440, 1440, 100), AspectClass.ULTRAWIDE_21_9),
            ((1920, 1080, 120), AspectClass.STANDARD_16_9),
            ((3840, 2160, 165), AspectClass.STANDARD_16_9_4K),
            ((1024, 768, 60), AspectClass.BIOS_OR_BOOT),
            ((640, 480, 60), AspectClass.BIOS_OR_BOOT),
            ((1080, 1920, 60), AspectClass.PORTRAIT),
        ]
        for (w, h, hz), expected in cases:
            c = classify_timing(InputTiming("DisplayPort", SignalState.SIGNAL_OK, w, h, hz))
            self.assertEqual(c.aspect_class, expected, f"failed for {w}x{h}@{hz}")
            self.assertTrue(c.is_stable_candidate)

    def test_intermediate_and_no_signal(self) -> None:
        setting = classify_timing(
            InputTiming("DisplayPort", SignalState.SETTING, 0, 0, 0, sync_lock=False)
        )
        self.assertEqual(setting.aspect_class, AspectClass.INTERMEDIATE)
        self.assertFalse(setting.is_stable_candidate)

        unlocked = classify_timing(
            InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 1080, 120, sync_lock=False)
        )
        self.assertEqual(unlocked.aspect_class, AspectClass.INTERMEDIATE)
        self.assertFalse(unlocked.is_stable_candidate)

        nosig = classify_timing(InputTiming("HDMI2", SignalState.NO_SIGNAL))
        self.assertEqual(nosig.aspect_class, AspectClass.NO_SIGNAL)
        self.assertTrue(nosig.is_stable_candidate)


class TestRealArkVconfParsing(unittest.TestCase):
    def test_usb_hub_bitmask_from_recon_05(self) -> None:
        m = _real_ark_usb_mapping()
        self.assertTrue(m.auto_setup)
        self.assertEqual(m.resolve_upstream("DisplayPort"), 1)  # HUB1
        self.assertEqual(m.resolve_upstream("HDMI2"), 3)        # HUB3
        self.assertIsNone(m.resolve_upstream("HDMI1"))          # upstream2 == 0 -> disconnected

    def test_parse_diag_win_5_and_diag_uw_1_snapshots(self) -> None:
        # Exact structure captured in sessions/diag-win-5.out
        diag_win_5 = {
            "memory/multiscreen/info": '{"mode":"on","HighQuality":"101","LowQuality":"100","off_appid":"","focused_appid":""}',
            "memory/multiscreen/state": '{"ver":"1","begin":{"style":"CPAP_MM"},"end":{"style":"PAM_FN"},"status":"PostCondition"}',
            "memory/multiscreen/current_configuration": json.dumps(
                {
                    "ScreenCount": 2,
                    "AppInfoList": [
                        {
                            "ScreenPosition": "Screen1",
                            "ScreenContentType": "Source",
                            "RscID": 1,
                            "AppID": "org.tizen.tv-viewer-sub1",
                            "SourceInfo": {"SourceType": "DisplayPort", "SourceName": "PC"},
                        },
                        {
                            "ScreenPosition": "Screen2",
                            "ScreenContentType": "Source",
                            "RscID": 2,
                            "AppID": "org.tizen.tv-viewer-sub2",
                            "SourceInfo": {"SourceType": "HDMI2", "SourceName": "PC"},
                        },
                    ],
                }
            ),
            "memory/multiscreen/topapplist": json.dumps(
                {
                    "state": "L_Screen2_DEFAULT_LL",
                    "topapplist": [
                        {
                            "ScreenPosition": "Screen1",
                            "AppId": "org.tizen.tv-viewer-sub1",
                            "SourceName": "PC",
                            "SourceType": "DisplayPort",
                        },
                        {
                            "ScreenPosition": "Screen2",
                            "AppId": "org.tizen.tv-viewer-sub2",
                            "SourceName": "PC",
                            "SourceType": "HDMI2",
                        },
                    ],
                }
            ),
            "db/smartmonitor/menu/usb_hub1_connection": 20,
            "db/smartmonitor/menu/usb_hub3_connection": 2,
            "memory/sysman/usb_upstream1": 1,
            "memory/sysman/usb_upstream3": 1,
        }
        st = parse_ark_vconf_snapshot(diag_win_5, stacked_overlay_active=True)
        self.assertTrue(st.multiview_on)
        self.assertEqual(st.layout_id, "L_Screen2_DEFAULT_LL")
        self.assertEqual(st.slots, ("DisplayPort", "HDMI2"))
        self.assertEqual(
            st.slot_viewer_apps, ("org.tizen.tv-viewer-sub1", "org.tizen.tv-viewer-sub2")
        )
        self.assertEqual(st.source_to_viewer_app["DisplayPort"], "org.tizen.tv-viewer-sub1")
        self.assertEqual(st.source_to_viewer_app["HDMI2"], "org.tizen.tv-viewer-sub2")
        self.assertEqual(st.source_to_sub_id["DisplayPort"], 1)
        self.assertEqual(st.source_to_sub_id["HDMI2"], 2)
        self.assertTrue(st.control_mode_active)  # PAM_FN detected!
        self.assertFalse(st.usb_upstream_known)  # Write-only mux unobserved without hint
        assert st.usb_mapping is not None
        self.assertEqual(st.usb_mapping.resolve_upstream("DisplayPort"), 1)
        self.assertEqual(st.usb_mapping.resolve_upstream("HDMI2"), 3)
        self.assertIn("DisplayPort", st.usb_mapping.pc_labeled_sources)
        self.assertIn("HDMI2", st.usb_mapping.pc_labeled_sources)

        # Single-view snapshot captured in sessions/diag-uw-1.out
        diag_uw_1 = {
            "memory/multiscreen/info": '{"mode":"off","HighQuality":"","LowQuality":"","off_appid":"org.tizen.tv-viewer","focused_appid":"org.tizen.tv-viewer-sub1"}',
            "memory/multiscreen/topapplist": "",
            "memory/eden/source/current_source": '{"source_type":"tv-service","uuid":"SOURCE_TYPE_DISPLAY_PORT"}',
        }
        st_single = parse_ark_vconf_snapshot(diag_uw_1, usb_upstream_hint=1)
        self.assertFalse(st_single.multiview_on)
        self.assertEqual(st_single.single_input_source, "DisplayPort")
        self.assertEqual(st_single.slots, ())
        self.assertTrue(st_single.usb_upstream_known)
        self.assertEqual(st_single.usb_upstream, 1)

    def test_parse_non_source_slot_and_non_pc_source_name(self) -> None:
        # Screen1 is a Tizen app (SourceType=""), Screen2 is HDMI2 labeled "Game Console" (NOT PC).
        snapshot = {
            "memory/multiscreen/info": '{"mode":"on"}',
            "memory/multiscreen/topapplist": json.dumps(
                {
                    "state": "L_Screen2_DEFAULT_LL",
                    "topapplist": [
                        {
                            "ScreenPosition": "Screen2",
                            "AppId": "org.tizen.tv-viewer-sub2",
                            "SourceName": "Game Console",
                            "SourceType": "HDMI2",
                        },
                        {
                            "ScreenPosition": "Screen1",
                            "AppId": "com.samsung.tv.cobalt-yt",
                            "SourceName": "",
                            "SourceType": "",
                        },
                    ],
                }
            ),
            "db/smartmonitor/menu/usb_hub3_connection": 2,
            "memory/sysman/usb_upstream3": 1,
        }
        st = parse_ark_vconf_snapshot(snapshot)
        # Positional alignment preserved: Screen1="", Screen2="HDMI2" (not shifted to index 0!)
        self.assertEqual(st.slots, ("", "HDMI2"))
        self.assertEqual(
            st.slot_viewer_apps, ("com.samsung.tv.cobalt-yt", "org.tizen.tv-viewer-sub2")
        )
        self.assertEqual(st.source_to_sub_id.get("HDMI2"), 2)
        assert st.usb_mapping is not None
        # Observed SourceName="Game Console" lacks "PC" -> must NOT be falsely assumed PC-labeled!
        self.assertNotIn("HDMI2", st.usb_mapping.pc_labeled_sources)


class TestControllerSafetyInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(STACKED_CFG)
        self.usb = _real_ark_usb_mapping()

    def _base_monitor(self, **overrides) -> MonitorState:
        defaults = dict(
            multiview_on=True,
            layout_id="L_Screen2_DEFAULT_LL",
            slots=("DisplayPort", "HDMI2"),
            focused_screen="Screen1",
            control_mode_active=False,
            single_input_source="",
            usb_upstream=1,
            usb_upstream_known=True,
            stacked_overlay_active=True,
            usb_mapping=self.usb,
            slot_viewer_apps=("org.tizen.tv-viewer-sub1", "org.tizen.tv-viewer-sub2"),
            source_to_viewer_app={
                "DisplayPort": "org.tizen.tv-viewer-sub1",
                "HDMI2": "org.tizen.tv-viewer-sub2",
            },
            source_to_sub_id={"DisplayPort": 1, "HDMI2": 2},
        )
        defaults.update(overrides)
        return MonitorState(**defaults)

    def test_noop_suppression_and_explicit_scaler_clamp_advisory(self) -> None:
        ctrl = MicroagentController(self.cfg)
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 1080, 120),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 3840, 1080, 60),
        }
        plan = ctrl.step(0, timings, self._base_monitor())
        self.assertEqual(plan.outcome, DecisionOutcome.NO_OP_ALREADY_RECONCILED)
        self.assertEqual(plan.actions, ())
        # Problem (c) MUST be explicitly flagged even when Problem (a) is reconciled!
        self.assertEqual(
            plan.scaler_fill_by_source["DisplayPort"],
            ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9,
        )
        self.assertEqual(
            plan.scaler_fill_by_source["HDMI2"],
            ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9,
        )

    def test_debounce_rejects_transient_flicker_and_short_no_signal(self) -> None:
        ctrl = MicroagentController(self.cfg)
        steady = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 1080, 120),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 3840, 1080, 60),
        }
        mon = self._base_monitor()
        self.assertEqual(ctrl.step(0, steady, mon).outcome, DecisionOutcome.NO_OP_ALREADY_RECONCILED)

        # Brief 1.5s HDMI2 blackout (< 4000ms no_signal_debounce_ms) then recovery -> ZERO actions.
        blackout = {
            "DisplayPort": steady["DisplayPort"],
            "HDMI2": InputTiming("HDMI2", SignalState.NO_SIGNAL),
        }
        self.assertEqual(ctrl.step(1000, blackout, mon).outcome, DecisionOutcome.DEBOUNCING)
        self.assertEqual(ctrl.step(2500, blackout, mon).outcome, DecisionOutcome.DEBOUNCING)
        self.assertEqual(ctrl.step(3000, steady, mon).outcome, DecisionOutcome.NO_OP_ALREADY_RECONCILED)

    def test_manual_override_cooldown_and_control_mode_and_popup_guards(self) -> None:
        ctrl = MicroagentController(self.cfg)
        timings_4k_1080 = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 2160, 60),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 1920, 1080, 60),
        }
        mon = self._base_monitor()
        # First tick commits baseline & plans PiP.
        p0 = ctrl.step(0, timings_4k_1080, mon)
        self.assertEqual(p0.outcome, DecisionOutcome.APPLY)
        self.assertTrue(any(a.action_type == "saved_preview_relaunch" for a in p0.actions))

        # User manually changes monitor to L_Screen2_SL_LL instead -> triggers 30s cooldown.
        user_mon = self._base_monitor(layout_id="L_Screen2_SL_LL", focused_screen="Screen2", usb_upstream=3)
        p1 = ctrl.step(1000, timings_4k_1080, user_mon)
        self.assertEqual(p1.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)
        self.assertEqual(p1.actions, ())

        # After cooldown expires, active Control Mode still suppresses layout relaunch.
        p2 = ctrl.step(
            35000,
            timings_4k_1080,
            self._base_monitor(
                layout_id="L_Screen2_SL_LL",
                focused_screen="Screen2",
                usb_upstream=3,
                control_mode_active=True,
            ),
        )
        self.assertEqual(p2.outcome, DecisionOutcome.SUPPRESSED_CONTROL_MODE)

        # Popup/OSD active also suppresses transitions.
        p3 = ctrl.step(36000, timings_4k_1080, user_mon, popup_or_osd_active=True)
        self.assertEqual(p3.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)
        self.assertIn("popup_or_osd", p3.reason)

    def test_saved_preview_includes_launchstyle_eden_and_preserves_viewer_apps_on_swap(self) -> None:
        ctrl = MicroagentController(self.cfg)
        # Trigger pc2_ultrawide_promote_top_slot -> swaps slots to ("HDMI2", "DisplayPort").
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 1920, 1080, 120),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 2560, 1080, 60),
        }
        plan = ctrl.step(0, timings, self._base_monitor())
        self.assertEqual(plan.outcome, DecisionOutcome.APPLY)
        sp_actions = [a for a in plan.actions if a.action_type == "saved_preview_relaunch"]
        self.assertEqual(len(sp_actions), 1)
        sp = sp_actions[0]
        # NUIApp.cs:335-345 requires non-empty launchstyle (eden) so SavedPreview is not dropped!
        self.assertEqual(sp.parameters["launchstyle"], "eden")
        self.assertEqual(sp.parameters["saved_preview_index"], 1)
        self.assertIn("launchstyle eden LaunchBy SavedPreview", sp.dry_run_command)
        # Viewer AppIds must follow their existing physical source across slot swaps!
        applist = sp.parameters["preset_entry"]["applist"]  # type: ignore[index]
        self.assertEqual(applist[0]["sourcetype"], "HDMI2")
        self.assertEqual(applist[0]["appid"], "org.tizen.tv-viewer-sub2")
        self.assertEqual(applist[1]["sourcetype"], "DisplayPort")
        self.assertEqual(applist[1]["appid"], "org.tizen.tv-viewer-sub1")

    def test_dry_run_shadow_mode_does_not_trip_rate_breaker_or_mask_manual_override(self) -> None:
        ctrl = MicroagentController(self.cfg)
        timings_4k_1080 = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 2160, 60),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 1920, 1080, 60),
        }
        mon = self._base_monitor()
        # Run 15 consecutive unapplied dry-run shadow ticks (> max_transitions_per_minute=8).
        for i in range(15):
            p = ctrl.step(i * 1000, timings_4k_1080, mon)
            self.assertEqual(p.outcome, DecisionOutcome.APPLY)
        self.assertFalse(ctrl.circuit_tripped)

        # If the user manually changes to the exact layout planned in dry-run, controller MUST
        # still detect manual override because no plan was ever committed.
        user_matched_plan = self._base_monitor(layout_id="L_PIP_LS_TOPRIGHT_LL")
        p_user = ctrl.step(16_000, timings_4k_1080, user_matched_plan)
        self.assertEqual(p_user.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)

        # Conversely, committing max_transitions_per_minute transitions within 60s MUST trip breaker.
        ctrl2 = MicroagentController(self.cfg)
        for i in range(self.cfg.max_transitions_per_minute):
            p = ctrl2.step(i * 1000, timings_4k_1080, mon)
            self.assertEqual(p.outcome, DecisionOutcome.APPLY)
            ctrl2.commit_applied_plan(p)
        p_tripped = ctrl2.step(10_000, timings_4k_1080, mon)
        self.assertTrue(ctrl2.circuit_tripped)
        self.assertIn("circuit_breaker_tripped", p_tripped.reason)

    def test_external_launch_models_mousecontrol_init_usb_reset_and_preserve_boot_kvm(self) -> None:
        ctrl = MicroagentController(self.cfg)
        # Single-input PC1 with USB already on HUB1 (1); both PCs active -> cold ExternalLaunch.
        mon_single = self._base_monitor(
            multiview_on=False,
            layout_id="",
            slots=(),
            focused_screen="",
            single_input_source="DisplayPort",
            usb_upstream=1,
            slot_viewer_apps=(),
            source_to_viewer_app={},
            source_to_sub_id={},
        )
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 1080, 120),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 1920, 1080, 60),
        }
        plan = ctrl.step(0, timings, mon_single)
        self.assertEqual(plan.outcome, DecisionOutcome.APPLY)
        action_types = [a.action_type for a in plan.actions]
        self.assertIn("external_launch", action_types)
        # Because MouseControl.cs:198-204 resets USB to TIZEN (0) on RequestReason.Init,
        # set_usb_source(1) MUST be emitted after external_launch!
        self.assertIn("set_usb_source", action_types)
        usb_act = [a for a in plan.actions if a.action_type == "set_usb_source"][0]
        self.assertEqual(usb_act.parameters["usb_port_upstream"], 1)
        self.assertTrue(any("kvm_c4_advisory" in w for w in plan.warnings))

        # Verify preserve_boot_kvm re-asserts booting PC2's HUB3 even across cold ExternalLaunch.
        ctrl_boot = MicroagentController(self.cfg)
        mon_boot = self._base_monitor(
            multiview_on=False,
            layout_id="",
            slots=(),
            focused_screen="",
            single_input_source="HDMI2",
            usb_upstream=3,
            slot_viewer_apps=(),
            source_to_viewer_app={},
            source_to_sub_id={},
        )
        boot_timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 1920, 1080, 60),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 1024, 768, 60),  # BIOS_OR_BOOT
        }
        p_boot = ctrl_boot.step(0, boot_timings, mon_boot)
        self.assertEqual(p_boot.outcome, DecisionOutcome.APPLY)
        usb_boot = [a for a in p_boot.actions if a.action_type == "set_usb_source"]
        self.assertEqual(len(usb_boot), 1)
        self.assertEqual(usb_boot[0].parameters["usb_port_upstream"], 3)

    def test_manual_usb_setup_auto_setup_false_skips_usb_actuation(self) -> None:
        ctrl = MicroagentController(self.cfg)
        mon_manual_usb = self._base_monitor(
            usb_mapping=_real_ark_usb_mapping(auto_setup=False),
            usb_upstream=1,
        )
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 1920, 1080, 120),
            "HDMI2": InputTiming("HDMI2", SignalState.SIGNAL_OK, 2560, 1080, 60),
        }
        plan = ctrl.step(0, timings, mon_manual_usb)
        self.assertEqual(plan.outcome, DecisionOutcome.APPLY)
        self.assertFalse(any(a.action_type == "set_usb_source" for a in plan.actions))
        self.assertTrue(any("auto_setup=False" in w for w in plan.warnings))

    def test_both_no_signal_never_fights_dpms(self) -> None:
        ctrl = MicroagentController(self.cfg)
        both_off = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.NO_SIGNAL),
            "HDMI2": InputTiming("HDMI2", SignalState.NO_SIGNAL),
        }
        p = ctrl.step(0, both_off, self._base_monitor())
        self.assertEqual(p.outcome, DecisionOutcome.SUPPRESSED_ALL_NO_SIGNAL)
        self.assertEqual(p.actions, ())

    def test_dry_run_actuator_and_simulator_refuse_armed_true(self) -> None:
        ctrl = MicroagentController(self.cfg)
        act = DryRunArkActuator()
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 2160, 60),
            "HDMI2": InputTiming("HDMI2", SignalState.NO_SIGNAL),
        }
        plan = ctrl.step(0, timings, self._base_monitor())
        self.assertEqual(plan.outcome, DecisionOutcome.APPLY)
        self.assertEqual(
            plan.scaler_fill_by_source["DisplayPort"],
            ScalerFillStatus.FULL_NATIVE_SINGLE_VIEW,
        )
        with self.assertRaises(RuntimeError):
            act.execute(plan, armed=True)
        self.assertTrue(act.execute(plan, armed=False))

        # run_trace must also enforce DryRunArkActuator's refusal when config.armed=True!
        raw_armed = json.loads(STACKED_CFG.read_text(encoding="utf-8"))
        raw_armed["armed"] = True
        armed_cfg = load_config_dict(raw_armed)
        trace = load_trace(LIFECYCLE_TRACE)
        with self.assertRaises(RuntimeError):
            run_trace(armed_cfg, trace)

    def test_circuit_breaker_trips_on_consecutive_errors(self) -> None:
        ctrl = MicroagentController(self.cfg)
        for i in range(self.cfg.max_consecutive_errors):
            ctrl.record_actuator_result(False, f"err-{i}")
        self.assertTrue(ctrl.circuit_tripped)
        timings = {
            "DisplayPort": InputTiming("DisplayPort", SignalState.SIGNAL_OK, 3840, 2160, 60),
            "HDMI2": InputTiming("HDMI2", SignalState.NO_SIGNAL),
        }
        p = ctrl.step(0, timings, self._base_monitor())
        self.assertEqual(p.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)
        self.assertIn("circuit_breaker_tripped", p.reason)

    def test_config_validation_rejects_invalid_layouts_duplicates_and_indices(self) -> None:
        base = json.loads(STACKED_CFG.read_text(encoding="utf-8"))

        # Unknown layout ID
        raw = json.loads(json.dumps(base))
        raw["rules"][2]["target"]["layout_id"] = "L_FAKE_LAYOUT"
        with self.assertRaises(ValueError):
            load_config_dict(raw)

        # SavedPreview-incompatible L_SINGLEVIEW_Screen1 (omits ScreenCount in MVLayoutSingleView.json)
        raw = json.loads(json.dumps(base))
        raw["rules"][2]["target"]["layout_id"] = "L_SINGLEVIEW_Screen1"
        with self.assertRaises(ValueError):
            load_config_dict(raw)

        # Duplicate sources in slots
        raw = json.loads(json.dumps(base))
        raw["rules"][2]["target"]["slots"] = ["DisplayPort", "DisplayPort"]
        with self.assertRaises(ValueError):
            load_config_dict(raw)

        # Negative saved_preview_index
        raw = json.loads(json.dumps(base))
        raw["saved_preview_index"] = -1
        with self.assertRaises(ValueError):
            load_config_dict(raw)

        # focus_screen="Screen2" on single-slot multiview rule
        raw = json.loads(json.dumps(base))
        raw["rules"][2]["target"]["slots"] = ["DisplayPort"]
        raw["rules"][2]["target"]["focus_screen"] = "Screen2"
        with self.assertRaises(ValueError):
            load_config_dict(raw)

        # Non-empty layout_id on single_input rule
        raw = json.loads(json.dumps(base))
        raw["rules"][0]["target"]["layout_id"] = "L_Screen2_DEFAULT_LL"
        with self.assertRaises(ValueError):
            load_config_dict(raw)

    def test_full_lifecycle_traces_for_both_configs(self) -> None:
        trace = load_trace(LIFECYCLE_TRACE)
        for cfg_path in (STACKED_CFG, STOCK_CFG):
            cfg = load_config(cfg_path)
            self.assertFalse(cfg.armed)
            self.assertEqual(cfg.saved_preview_index, 1)
            results = run_trace(cfg, trace)
            self.assertEqual(len(results), len(trace["events"]))
            # Verify key safety checkpoints in the lifecycle trace:
            self.assertEqual(results[1].plan.outcome, DecisionOutcome.DEBOUNCING)            # transient Setting held
            self.assertEqual(results[4].plan.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)
            self.assertEqual(results[5].plan.outcome, DecisionOutcome.SUPPRESSED_MANUAL_OVERRIDE)
            self.assertEqual(results[6].plan.outcome, DecisionOutcome.DEBOUNCING)
            self.assertEqual(results[7].plan.outcome, DecisionOutcome.SUPPRESSED_CONTROL_MODE)
            self.assertEqual(results[14].plan.outcome, DecisionOutcome.SUPPRESSED_ALL_NO_SIGNAL)
            self.assertEqual(results[15].plan.outcome, DecisionOutcome.DEBOUNCING)           # wake debounce
            # Final wake launches Multi View cleanly via ExternalLaunch and re-asserts USB HUB1
            self.assertEqual(results[16].plan.outcome, DecisionOutcome.APPLY)
            self.assertTrue(any(a.action_type == "external_launch" for a in results[16].plan.actions))
            self.assertTrue(any(a.action_type == "set_usb_source" for a in results[16].plan.actions))
            self.assertEqual(results[16].monitor_after.usb_upstream, 1)
            # Every emitted action must explicitly flag verified_live=False (honest gate discipline)
            for r in results:
                for act in r.plan.actions:
                    self.assertFalse(act.verified_live)
                    self.assertTrue(act.entry_point)

            # Shadow dry-run mode (simulate_state_updates=False) must complete cleanly with 0 crashes/breaker trips.
            shadow_results = run_trace(cfg, trace, simulate_state_updates=False)
            self.assertEqual(len(shadow_results), len(trace["events"]))
            self.assertFalse(
                any("circuit_breaker_tripped" in r.plan.reason for r in shadow_results)
            )


if __name__ == "__main__":
    unittest.main()
