# Ark Gen 2 Built-in KVM / Multi View Microagent (Dry-Run & Simulator Prototype)

Offline, zero-dependency Python 3 prototype for automating the **Samsung Odyssey Ark Gen 2's own Multi View & USB-hub KVM** based on per-PC active input timings (`DisplayPort`, `HDMI2`, etc.).

> **Safety & Live-Verification Boundary**
> - **Does NOT assume an Elgato capture card or OBS.**
> - **Does NOT touch any live monitor, SDB, D-Bus, network socket, or `run_gate.sh`.**
> - **A passing offline dry-run simulation does NOT prove live Ark timing sensing or live actuation.** Every planned action is flagged `verified_live=False` until supervised experiments `E1`–`E3` pass.
> - **Multi Control (`MultiControlApp`/MCF) is NOT the PC KVM** — it is a Wi-Fi Samsung-device sharing stack that exits in Multi View and disables itself on PC sources. It is excluded completely.
> - **Explicitly separates three independent problems (and five Ark ID domains: source, slot, viewer AppId, TVS `subId`, USB upstream):**
>   1. **(a) Layout slot selection / swapping / resizing** — code-evidenced (`[UNVERIFIED LIVE]`) via stock `com.samsung.tv.multiscreen` AppControl (`launchstyle=eden LaunchBy=SavedPreview` / `LaunchBy=ExternalLaunch` / `ExternalRequest=ChangeFocus` / `MobileControl` / `TerminateBy`) + optional volatile `MVLayout2Screen.json` overlay (geometry proven in G2/G3).
>   2. **(b) Built-in KVM focus & USB upstream switching** — stock `ChangeFocus` moves **UI/audio focus ONLY** and exits Control Mode (does **not** switch USB); native `smartmonitor_edge_detect` exits Control Mode to Tizen (no direct PC-to-PC transfer). Direct D-Bus `org.tizen.system.storage.BlockManager.UsbDeviceSetUsbSource` is `[UNVERIFIED LIVE]`, write-only (no managed getter), and carries a known MSView Control-Mode desync hazard (must be evaluated in `E1`/`E3` before enabling).
>   3. **(c) Dual-PBP scaler 16:9 horizontal clamp (`tvvideosink-area` `1934x1088`)** — **STILL BLOCKED** in dual-PBP; every plan explicitly emits `scaler_fill_status` so ultrawide PBP moves are never misrepresented as full-width pixel fill.

See [`CONTROL-SURFACE-AND-DESIGN.md`](./CONTROL-SURFACE-AND-DESIGN.md) for the complete evidence-cited control-surface map, ranked execution venues, rejected routes, Muse/GLM reconciliation, and supervised live-test plan (`E1`–`E4`).

## Directory Layout

- `CONTROL-SURFACE-AND-DESIGN.md` — Phase 1 control-surface map, Phase 2 architecture/contracts, Phase 4 supervised live-test plan.
- `kvm_microagent/`
  - `models.py` — immutable state, timing, plan, action, and `ScalerFillStatus` types separating `(source, slot, viewer_app_id, tvs_sub_id, usb_upstream)`.
  - `classifier.py` — deterministic timing/aspect classifier (`3840x1080`, `2560x1080`, `1920x1080`, `1920x540`, `3840x2160`, BIOS/low-res, intermediate, no-signal) + scaler-fill status calculation.
  - `rules.py` — JSON policy loader & evaluator mapping per-PC timing profiles to layout + slot assignment + focus + KVM USB policy.
  - `controller.py` — stateful reconciliation engine (debounce, no-op suppression, manual override detection + cooldown, active Control Mode & popup/OSD guards, `auto_setup` guard, `MouseControl` `Init` USB-reset modeling, viewer-instance preservation across swaps, sleep/BIOS/both-off fail-safes, deferred `commit_applied_plan` so dry-run shadow loops never false-trip the circuit breaker).
  - `adapters.py` — isolated observer/actuator interfaces, real Ark Gen 2 `vconf` (`topapplist`, `current_configuration`, `state`, `info`, USB bitmasks) parser (tested against real `diag-win-5` / `diag-uw-1` / `recon-05` snapshots), and strictly dry-run Tizen command planner (`DryRunArkActuator`, refuses `armed=True`).
  - `simulator.py` & `cli.py` — offline trace simulator & CLI.
- `configs/`
  - `dual-pc-stacked-and-pip.example.json` — full rule profile (stacked 32:9, asymmetric LS/SL, PiP, 4K single-view, BIOS-safe, sleep promotion; uses dedicated `saved_preview_index=1` so owner preset `0` `"My Multi View 1"` is preserved).
  - `stock-only-no-overlay.example.json` — conservative stock-only profile (zero `MVLayout2Screen.json` bind mount required; uses dedicated `saved_preview_index=1`).
- `traces/dual-pc-lifecycle.trace.json` — synthetic lifecycle trace covering boot/BIOS, mode-switch flicker, `3840x1080`, `2560x1080`, `1920x1080`, `1920x540`, `3840x2160`, manual override + cooldown, active Control Mode, PC2 sleep, both-PC sleep, and wake recovery.
- `tests/test_microagent.py` — deterministic unit & safety-invariant test suite.

## Running Offline Simulations & Tests

From `/mnt/d/Projects/research/samsung-ark-gen2/impl/kvm-microagent`:

```sh
# 1. Run deterministic simulation (stacked + PiP + 4K + BIOS + sleep + manual override)
python3 -m kvm_microagent simulate \
  --config configs/dual-pc-stacked-and-pip.example.json \
  --trace traces/dual-pc-lifecycle.trace.json

# 2. Run conservative stock-only config against the same trace
python3 -m kvm_microagent simulate \
  --config configs/stock-only-no-overlay.example.json \
  --trace traces/dual-pc-lifecycle.trace.json

# 3. Validate config files
python3 -m kvm_microagent validate-config \
  --config configs/dual-pc-stacked-and-pip.example.json
python3 -m kvm_microagent validate-config \
  --config configs/stock-only-no-overlay.example.json

# 4. Run the full unit & safety-invariant test suite
python3 -m unittest discover -s tests -v
```

## What Is NOT Yet Live-Verified

1. **`IAVControl.GetResolution` + `ISignalSubscriber` on `Profile.Main, subId=0,1,2`** from a standalone root `.NET` process (API shape is code-verified in `TVService.dll`, `GameBarAPI.cs`, `AVDataManager.cs`; `IVideoControl.GetSRCSize` in `probe2-get-1` returned normalized `1920x1080` and did NOT show wire timing; live per-sub timing readback & `MultiviewAPI.GetFocusedAppid` are **Experiment E1**, strictly read-only).
2. **Stock `ExternalRequest=ChangeFocus` & owner Control Mode KVM flow** — confirming UI focus moves without switching USB and stock Control entry routes HID to HUB1/HUB3 (**Experiment E2a**, zero file writes).
3. **Live `launchstyle=eden LaunchBy=SavedPreview` relaunch latency / visual smoothness** when hot-switching a dedicated `mmosavefile` preset slot while Multi View is open (code-verified in `NUIApp.cs:335-345` + `MVPreviewRequestControl.cs:146,318-352`; live check with full `mmosavefile` backup/restore is **Experiment E2b**).
4. **Direct D-Bus `org.tizen.system.storage.BlockManager.UsbDeviceSetUsbSource`** argument signature, Cynara/SMACK acceptance from UID 0 `User`, whether any readback getter exists, and whether out-of-band muxing desyncs with `MSView` Control Mode (**Experiment E1** read-only introspection + **Experiment E3** reversible test).
5. **Dual-PBP `tvvideosink-area` 16:9 horizontal clamp removal** — **NOT** solved by this microagent; tracked separately as read-only Enlightenment/`libvirtualscreen-linker`/`tvvideosink` analysis (`HANDOFF.md §8` #2).
