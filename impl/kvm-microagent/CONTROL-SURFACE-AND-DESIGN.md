# Samsung Odyssey Ark Gen 2 — Built-in KVM / Multi View Microagent: Control-Surface Map, Architecture & Supervised Live-Test Plan

**Status:** Research + offline dry-run prototype (cross-checked against primary decompiled code and independent Muse/GLM reviews, 2026-11-26). **Zero live monitor commands were run in this slice. Passing offline simulations do NOT prove live Ark timing sensing or live actuation.**  
**Target hardware:** Samsung Odyssey Ark Gen 2 (`LS55CG970NNXGO`, `T-OSCPCWWC-0090-2231.1`, Tizen 9.0, OscarP SoC, native panel `3840x2160`).  
**Scope boundary:** This design targets the Ark's **own** Multi View / KVM / TVService / USB-switch stack. It does **not** assume an Elgato capture card or OBS (`host-kit/windows/capture-agent/` is an unrelated fallback artifact and is untouched).

---

## 0. Separate Control Planes & Five Identity Domains (Do Not Conflate)

Any credible Ark Gen 2 automation must explicitly separate three independent problem areas (spanning six control planes: slot/source assignment, layout geometry, UI focus, USB ownership, input-timing sensing, and scaler fill) and five distinct ID domains (`physical source`, `screen slot`, `viewer AppId`, `TVS (Profile.Main, subId) handle`, and `USB upstream`):

| Problem | Question | Evidenced Status on Ark Gen 2 |
| --- | --- | --- |
| **(a) Layout slot selection, resizing, swapping & source assignment** | Which Multi View layout (`L_Screen2_DEFAULT_LL`, `L_Screen2_LS_LL`, `L_Screen2_SL_LL`, `L_PIP_*`, custom stacked JSON, or exit to single-view) is active, and which PC (`DisplayPort` / `HDMI2`) sits in `Screen1` vs `Screen2`? | **Code-evidenced candidate (`[UNVERIFIED LIVE]` for AppControl execution):** stock Tizen AppControl (`com.samsung.tv.multiscreen`: `launchstyle=eden LaunchBy=SavedPreview`, `LaunchBy=ExternalLaunch`, `ExternalRequest=ChangeFocus`, `MobileControl=*`, `TerminateBy`) + optional volatile bind-mounted `MVLayout2Screen.json` (geometry proven in G2/G3). *(Note: `L_SINGLEVIEW_*` omits `ScreenCount` in `MVLayoutSingleView.json` and is not a valid `SavedPreview` layout.)* |
| **(b) Built-in KVM focus & USB upstream switching** | Which PC owns the Ark's USB hub upstream port (`USB_SWITCH_HUB1..4` vs `USB_SWITCH_TIZEN`) and Multi View pane/audio focus? | **Split & `[UNVERIFIED LIVE]`:** `ExternalRequest=ChangeFocus` moves **UI/audio focus ONLY** (exits Control Mode; does **not** switch USB). Native `smartmonitor_edge_detect` exits Control Mode to Tizen (no direct PC-to-PC transfer). Hardware USB switching uses `UsbDevice.SetUsbSource` → D-Bus `org.tizen.system.storage.BlockManager.UsbDeviceSetUsbSource`, which is **unproven live**, **write-only** (no managed getter), and carries a **known `MSView` Control-Mode desync hazard** (see §1.2B). Per-pane `ControlModeOn(pos)` is in-process `MSView.dll` only (`MobileControl=CONTROL_ON` hardcodes `Screen2`). |
| **(c) Making a `3840x1080` (32:9) PBP stream fill a full-width slot without 16:9 pillarboxing** | Once a PC is placed in a `3840x1088` stacked Multi View pane, does its video image fill all `3840px` horizontally? | **STILL BLOCKED IN DUAL-PBP.** Live Probe v2 (`diag-win-5/6/7`, `probe2-get-1`, `crop-wide-1`, `crop-half-1`) proved `tvvideosink-area` (PID 240 `tvs-daemon`) clamps dual-PBP subsurfaces to `1934x1088+953+0` (top) and `1906x1072+967+1088` (bottom). Moving a PC between slots or moving UI focus **cannot** cure this clamp; only leaving Multi View (single-view Game Mode) or a future compositor/`tvvideosink` unlock fills `3840px` for `32:9`. |

---

## 1. Phase 1 — Evidence-Backed Control-Surface Map

Every claim below cites primary decompiled code (`decompiled/`), pulled firmware binaries (`sessions/pull-{02,03,libavoc-1}.out/`), or live device reports (`sessions/*.out/`). Claims not yet executed on the live monitor are marked `[UNVERIFIED LIVE]` or `[INFERENCE]`.

### 1.1 Input Timing, Active Resolution, Aspect, Refresh, No-Signal & Source-Change Detection

| Surface | Exact API / Key / Signal | Scope (Per-Source vs Main-Only) | Citation | Live Status |
| --- | --- | --- | --- | --- |
| **Per-pane active timing & aspect** | `TVServiceAPI.Instance().CreateAVControl(Profile.Main, ushort subId).GetResolution(ref Resolution, ResolutionInformation)` → `horizontal`, `vertical`, `frequency` (centi-Hz; GameBar computes `(frequency + 50) / 100`), `hFrequency`, `scanType`, `aspectRatio`, `hTotal`, `vTotal`, `SyncLock`, `IsPipDisable` | **Per-`subId` handle** (`subId=0` single-view main; `subId=1` `tv-viewer-sub1`; `subId=2` `tv-viewer-sub2`). Backed by `libtvs-ext.so` `TCPipelineExt::GetResolution(tztv_resolution_e&, TSResolution&)`. | `decompiled/Tizen.TV.Broadcast.TVService/.../IAVControl.cs:12`; `AVControl.cs:91,154`; `ResolutionInformation.cs:5-295`; `GameBarAPI.cs:320-346` (`subId=1`); `com.samsung.tv.gamebar/.../AVDataManager.cs:133-161` (`subId=0`) | **`TVServiceAPI` IPC + Cynara proven on `Main(1) sub=0..3` in `probe2-get-1`, but `IVideoControl.GetSRCSize` returned normalized `1920x1080` for all handles; `IAVControl.GetResolution` itself is API-plausible yet `[UNVERIFIED LIVE]` (Experiment E1).** |
| **Per-pane signal / no-signal / active source** | `TVServiceAPI.Instance().CreateSourceControl(Profile.Main, ushort subId)` → `GetCurrentSourceInfo(ref Source)`, `GetSourceState(ref SourceState)` (`None=-1, Setting=0, SignalOk=1, NoSignal=2, NotSupport=3, NoUHDrSource=4`), `IsActive(ref bool)`, `CheckSourceStatus(List<Source>, ref SortedDictionary<Source, SourceStatus>)` | **Per-`subId` handle** (`sub1..sub4` used directly by `MVSourceStateManager.GetExtSourceState`). | `decompiled/Tizen.TV.Broadcast.TVService/.../ISourceControl.cs:13-19`; `SourceState.cs:3-11`; `decompiled/ScreenOnScreen/.../MVSourceStateManager.cs:127-135` | `[UNVERIFIED LIVE]` from standalone probe; actively used by `ScreenOnScreen` on-device. |
| **Per-pane event callbacks (timing, no-signal, unplug, source change)** | `TVServiceAPI.Instance().CreateSignalSubscriber(callback).Subscribe(SignalType, userData, Profile.Main, ushort screenId)`: `SignalExtSourceChangeStart=25`, `SignalExtSourceSignalOk=26`, `SignalExtSourceNotSupport=27`, `SignalExtSourceNoSignal=28`, `SignalExtSourceUnplug=29`, `SignalExtSourceStop=30`, `SignalResolutionChanged=66`, `SignalSourceStateChanged=73`, `SignalPictureSizeChange=82`, `SignalSourceInfoChange=128`, `SignalSourceChangeFinished=190`, `SignalSourceStateChangedEx=191` | **Per-`(Profile, screenId)`** (`MVSourceStateManager.SubscribeExtSourceState` loops `Sub1..TotalNumOfSimultaneousSupportedHDMI`; `GameBarAPI` subscribes `SignalResolutionChanged=66` on `(Main, 1)`). | `decompiled/Tizen.TV.Broadcast.TVService/.../ISignalSubscriber.cs:7`; `SignalType.cs:15-181`; `MVSourceStateManager.cs:47-143`; `GameBarAPI.cs:208-223,399-432` | `[UNVERIFIED LIVE]` from standalone probe (callback loop, Cynara, per-sub emission vs coalescing, and `SignalData` payload are all unproven — Experiment E1). |
| **VRR dynamic refresh rate** | `vconf` `memory/gamebar/vrr_frequency` (or `VconfConfig.VCONF_VRR_FREQUENCY`), watched by GameBar when `IsCurrentResolutionVRR()` | Main/GameBar source only (`[INFERENCE]`: inactive in PBP because Game Mode is off in Multi View). | `com.samsung.tv.gamebar/.../AVDataManager.cs:55,163-176` | Not needed for PBP; useful in single-view. |
| **Multi View slot ↔ source ↔ viewer AppId ↔ TVS `RscID` & Control state** | `vconf` keys: `memory/multiscreen/info` (`{"mode":"on"|"off",...}` — **note:** `MVInfoController.cs:93,153` clears `focused_appid` to `""` whenever `mode=="on"`, populating it only on `SetInfoVconfOff`), `memory/multiscreen/state` (`{"begin":{"style":...},"end":{"style":...},"status":"PostCondition"}`, where `"PAM_FN"` indicates Control Mode), `memory/multiscreen/topapplist` (`{"state":"<viewing_layout_id>","topapplist":[...]}` — always reports `GetNormalOrPIPMVState` per `ScreenListManager.cs:937`), `memory/multiscreen/current_configuration` (`{"ScreenCount":2,"AppInfoList":[{"ScreenPosition":"Screen1","RscID":1,"AppID":"org.tizen.tv-viewer-sub1","SourceInfo":{"SourceType":"DisplayPort","SourceName":"PC"}},...]}`), `memory/multiscreen/ui_mode`, `memory/multiscreen/num_of_ui_screen` | **Per-screen JSON array** (`Screen1..Screen5`) + global viewing/Control state. Does **not** carry wire timing, live MV focus, or USB mux position. | `decompiled/MSView/MSView.Controls.Common/MVInfoController.cs:85-179`; `ScreenListManager.cs:935-980`; `CurrentConfigurationDataControl.cs`; `StateMachineControl.cs:268-305`; live dumps in `sessions/diag-win-5.out`, `sessions/diag-pbp-1.out` | **VERIFIED LIVE** (`diag-win-5`, `diag-pbp-1`, `diag-uw-1`). |
| **Live Multi View focused app & layout callbacks** | `Tizen.TV.Multiview.MultiviewAPI` (`libcapi-multiview-tv.so`): `Create(appId)`, `GetMode`, `GetCurrentLayoutId`, `GetNextLayoutId`, `GetFocusedAppid`, `IsLayoutControlMode`, `AddLayoutChangedCallback` | Global layout & live focused `AppId` (required because `vconf` `info.focused_appid` is empty while MV is ON). | `decompiled/Tizen.TV.Multiview/Tizen.TV.Multiview/MultiviewAPI.cs:15-200` (requires `internal/default/platform` privilege) | `[UNVERIFIED LIVE]` from root standalone process (Experiment E1). |
| **Physical cable/port presence & PC mode flags** | `memory/sysman/dp1`, `memory/sysman/hdmi1`, `memory/sysman/hdmi2` (`1`=active/connected, `2`=cable/inactive in `diag-uw-1`); `db/source-list/{dp1,hdmi1,hdmi2}-pcmode` (`1`=PC mode); `Tizen.TV.Service.SourceList.SourceList.GetSourceList` / `NotifySourceListChanged` | **Per physical port.** | `sessions/diag-uw-1.out` cmd 7 (`dp1=1, hdmi1=2, hdmi2=1, dp1-pcmode=1, hdmi2-pcmode=1`); `Tizen.TV.Service.SourceList/SourceList.cs:26-107` | **VERIFIED LIVE** (`diag-uw-1`). |
| **AVOC resolution/PC-info D-Bus APIs** | `libavoc.so` (`org.tizen.tv.avoc` `/org/tizen/tv/avoc` `org.tizen.tv.avoc.AvOutputControl`): `avoc_get_picture_resolution_data`, `avoc_get_vid_src_pc_info`, `avoc_get_pc_mode`, `avoc_get_wide_gaming`, `avoc_get_refresh_rate`, `avoc_get_picture_information` | Desktop/source-indexed (`desktop_id` / `SourceInfo`); fallback if `IAVControl.GetResolution` fails E1. | `nm -D sessions/pull-libavoc-1.out/extracted/usr/lib/libavoc.so`; `GameBarAPI.cs:270-318`; `com.samsung.tv.gamebar/.../AvocdEx.cs:102-248` | Library pulled & verified; `[UNVERIFIED LIVE]` as per-sub sensor. |

**Important gaps for timing & inactive inputs:**
1. Even a working `IAVControl.GetResolution` sensor proves **timing sensing only** — it exposes no UI-focus, USB-ownership, or scaler-fill fields (GLM A6). Separate oracles are required for each plane (`MultiviewAPI`/`vconf` for focus/layout, physical HID/D-Bus for USB, `enlightenment_info -hwc_wins` for scaler fill).
2. When a PC input is **not** currently attached to an active `tv-viewer` / `tv-viewer-subN` pipeline (e.g., in single-view mode where only PC1 is live on `subId=0`), `memory/sysman/{dp1,hdmi2}` and `ISourceControl.CheckSourceStatus` report port connection/status, whereas `IAVControl.GetResolution` requires an active TVS pipeline (`[INFERENCE]` — measured explicitly in Experiment E1c).

---

### 1.2 Built-in KVM, Multi Control & USB Upstream Focus

#### A. "Multi Control" is NOT the Ark Multi View KVM
Decompiled primary evidence confirms `com.samsung.tv.MultiControlApp`, `com.samsung.tv.MultiControl-Service`, `CompSettingMultiControl`, `Samsung.Tizen.Mcf`, and `libtzsh_kvm_service.so` implement **Samsung Multi Control** (Wi-Fi/MCF keyboard/mouse/clipboard sharing with nearby Galaxy devices). It explicitly blocks execution whenever Multi View is ON or a PC HDMI source is active:
- `decompiled/MultiControlApp/MultiControlApp.Common/AppLaunchPreConditions.cs:83-96`:
  - `if (IsMultiViewOn())` → toast `COM_SID_MC_CDNOV_THIS_FEATURE_IS_NOT_AVAILABLE_ON_MULTI_VIEW` and returns `false`.
  - `if (InputSource.IsCurrentSourceHDMI())` → toast `TV_SID_MC_CEJUL_MULTI_CONTROL_CAN_T_BE_SET_UP_WHEN_A_PC_IS_THE_CURRENT_SCREEN` and returns `false`.
- `decompiled/MultiControlApp/MultiControl/Program.cs:321-323,465-467`: exits initialization when Multi View is ON.
- `decompiled/MultiControlService/MultiControlService.Common/HDMIEventReceiver.cs:8-149`: watches `memory/system/source_type` and flips `db/multicontrol/enable` on PC↔non-PC transitions (interference hazard noted by Muse §5.4: preflight must verify `db/multicontrol/enable=0` and leave it untouched).

#### B. How the Ark's Actual Built-in KVM Works (All Dynamics Code-Inferred Until E2a/E3)
1. **Upstream-to-input binding (vconf bitmasks):** `decompiled/MSView/MSView.Controls.Mouse/USBHubControl.cs:21-83`:
   - Scans `i = 0..3` over `memory/sysman/usb_upstream1..4` (skipping `0` when `CommonConfig.IsGameScreenMonitor == true`) and `db/smartmonitor/menu/usb_hub1..4_connection`.
   - Each `usb_hubN_connection` is a bitmask over `InputSourceList = ["HDMI1", "HDMI2", "HDMI3", "HDMI4", "DisplayPort"]` (bits 0..4, LSB = `HDMI1`).
   - **Live values captured on this Ark (`sessions/recon-05.out` cmd 1):**
     - `db/menu/connection/external_device_manager/usb_source_setup = 0` (`CommonConfig.IsUSBSourceSetupAuto == true`)
     - `usb_hub1_connection = 20` (`0b10100` → `HDMI3` + **`DisplayPort`**), `usb_upstream1 = 1` (connected) → **PC1 (DisplayPort) = `USB_SWITCH_HUB1` (`1`)**
     - `usb_hub2_connection = 1` (`0b00001` → `HDMI1`), `usb_upstream2 = 0` (skipped on game-screen monitor)
     - `usb_hub3_connection = 2` (`0b00010` → **`HDMI2`**), `usb_upstream3 = 1` (connected) → **PC2 (HDMI2) = `USB_SWITCH_HUB3` (`3`)**
     - `usb_hub4_connection = 0`, `usb_upstream4 = 0`
   - If two active PCs ever map to the **same** connected upstream hub (e.g., `DisplayPort` + `HDMI3` on `HUB1`), `USBHubControl.GetDualMonitorScreenPosition` treats them as one dual-monitor PC and no USB switch occurs.
2. **Input-label / PC-mode gate (often missed!):**
   - `USBHubControl.SetUsbPortUpstream` (`USBHubControl.cs:118`) and `MouseControl.OnReceived` (`MouseControl.cs:222`) check **`curTopApp.SourceName.Contains("PC")`**. If an input's edit/detected name does not contain `"PC"`, built-in KVM silently refuses to switch USB upstream! (`diag-win-5` and `current_configuration` confirm both `DisplayPort` and `HDMI2` on this unit currently have `SourceName="PC"` and `db/source-list/{dp1,hdmi2}-pcmode=1`.)
   - `USBHubControl.SetUsbPortUpstream` (`:126-130`) also checks `CommonConfig.IsUSBSourceSetupAuto` (`usb_source_setup == 0`); when set to Manual, the microagent refuses to override the owner's USB port lock.
3. **Hardware USB hub switch call chain (WRITE-ONLY from managed code):**
   - `USBHubControl.SetUsbPortUpstream` (`:129`) → `Tizen.TV.System.Manager.UsbDevice.SetUsbSource((UsbPortUpstream)(upstreamIndex + 1))` (`USB_SWITCH_TIZEN=0, HUB1=1, HUB2=2, HUB3=3, HUB4=4`, `Tizen.TV.System.dll`).
   - `USBHubControl.UnSetUsbPortUpstream` (`:145`) → `UsbDevice.SetUsbSource(UsbPortUpstream.USB_SWITCH_TIZEN)`.
   - `UsbDevice.cs:349-353` P/Invokes `/usr/lib/libcapi-system-usbdevice.so` → `usb_device_set_usb_source(value)` after checking Cynara privilege `http://tizen.org/privilege/internal/default/platform`.
   - `libcapi-system-usbdevice.so` (`nm -D` + `strings` verified) wraps `block_manager_call_usb_device_set_usb_source_sync` over **System D-Bus**:
     - Service: `org.tizen.system.storage`
     - Object path: `/Org/Tizen/System/Storage/Block/Manager`
     - Interface: `org.tizen.system.storage.BlockManager`
     - Method: `UsbDeviceSetUsbSource` (`int32` enum `0..4`, exact D-Bus introspection signature and presence/absence of any getter to verify in Experiment E1).
   - **No managed `GetUsbSource` API exists** in `Tizen.TV.System.dll`; current USB mux position is write-only unless D-Bus introspection in E1 exposes a getter.
   - *(Secondary SmartMonitor API discovered)* `Tizen.TV.System.UsbSwitch.UsbSwitchAPI.SetUsbSwitch(int nMode)` → `/usr/lib/libep-device-alarm-manager-interface.so:ep_set_usb_path(int)`, gated on `product.smart_monitor_feature_support || product.signage_5k_feature_support`. On Ark Gen 2, `MSView` uses `UsbDevice.SetUsbSource`, not `UsbSwitchAPI`.
4. **Control Mode, Live `PAM_FN` Evidence, & Edge-Detect lifecycle:**
   - `MouseControl.OnChangeStatus` (`MouseControl.cs:138-214`):
     - Entering `Control` mode (`L_CONTROL_SCREEN{1..5}_L`, `LegacyStyle: "PAM_FN"`) calls `UpdateInputRegion` (excludes focused pane from MSView NUI overlay input region), calls `USBHubControl.SetUsbPortUpstream(...)`, and attaches `EventReceiver("tizen.system.event.smartmonitor_edge_detect")`.
     - Leaving Control Mode, **cold-launching Multi View (`RequestReason.Init == 0`, `MouseControl.cs:198-204`)**, or **terminating Multi View from Control Mode (`RequestReason.Terminate`, `MouseControl.cs:153-160`)** calls `UnSetUsbPortUpstream()` (returning USB hub to `USB_SWITCH_TIZEN = 0`).
     - Returning from SuspendStandby while in Control Mode re-applies `SetUsbPortUpstream` (`PowerManager.cs:83`).
   - **Live `PAM_FN` observation (`sessions/diag-win-5.out`, `diag-pbp-1.out`, `crop-wide-1.out`, `crop-half-1.out`):** Multiple live captures recorded `memory/multiscreen/state` ending in `"style":"PAM_FN"` (`Status.PostCondition`) while `memory/multiscreen/topapplist` retained `"state":"L_Screen2_DEFAULT_LL"` (`ScreenListManager.cs:937` writes `GetNormalOrPIPMVState`) and BOTH stacked VS panes stayed visible at `3840x1088+0+0` and `3840x1072+0+1088`. Live USB HID switching and Control-Mode entry/exit dynamics remain `[UNVERIFIED LIVE]` (Experiment E2a).
   - `MouseControl.OnReceived` (`:216-249`): when `smartmonitor_edge_detect` fires and `SourceName.Contains("PC")` + `IsUSBSourceSetupAuto`, it **ignores the event payload** and calls `StateChangeFacade.ChangeControlModeOffByChangingViewing()` (exits Control Mode to Tizen; **never** transfers USB directly PC1→PC2). Archive scans found 1 receiver (`MSView.dll`) and 0 emitters in pulled binaries.
5. **Callable focus/KVM surfaces & C4 desync hazard (Reconciling Muse C4 / GLM A2,A4):**
   - **Pane + audio focus (stock AppControl — UI/audio ONLY):** `ExternalRequest=ChangeFocus` + `RequestData={"ScreenPosition":"Screen1"|"Screen2"}` (`ExternalRequestControl.cs:344-407`, `MVRequester.cs:33-50`). Exits Control Mode if active (returning USB to Tizen!), restores from SingleView if needed, then calls `FocusControl.MoveFocus(pos)`. `MouseControl` does **not** subscribe to `FocusControl.OnChangeFocus`; **`ChangeFocus` never switches USB to the target PC.**
   - **Control Mode off (stock AppControl):** `MobileControl=CONTROL_OFF` (`MobileRequestControl.cs:149-151,229-236`) → `ChangeControlModeOffByChangingViewing()`.
   - **Control Mode on (gap) & direct D-Bus mux risk:** Stock `MobileControl=CONTROL_ON` hardcodes `Screen2` (`MobileRequestControl.cs:219-227`); per-pane `StateChangeFacade.ChangeControlModeOnByAuto(pos)` is in-process `MSView.dll` only. Direct hardware USB routing via `UsbDeviceSetUsbSource` (`set_usb_source` in the prototype) is an **`[UNVERIFIED LIVE]` candidate with known C4 risks**: (1) it is write-only with no managed readback, (2) it operates out-of-band of `MSView` Control Mode so input-region/key-grab state can desync, and (3) `MSView` overwrites the mux on `RequestReason.Init` cold launches, Control transitions, and SuspendStandby wake. **Experiment E3** must test whether direct muxing works cleanly or conflicts with `MSView`; if it conflicts, automated USB switching must escalate to Rank 2 in-process `MSView.dll` Control Mode transitions (or stay focus-only + manual Control entry).

---

### 1.3 Multi View Layout, Size, Position, Swap, Preset & Source-to-Screen Control Surfaces

#### A. Available Ark Gen 2 Landscape Layouts (240×135 grid; 16 px/unit nominal)
Verified from `extracted/layouts/ARK/MVLayout2Screen.json`, `MVLayoutPIP.json`, `MVLayoutSingleView.json`, `UltraWide/MVLayoutUltraWide2Screen.json`, and `impl/MVLayout2Screen.stacked.json`:
- **Stock 2-screen (`ARK/MVLayout2Screen.json`):**
  - `L_Screen2_DEFAULT_LL` (`CPAP_MM`): Screen1 `5,35 120x68` (16:9 left) | Screen2 `121,35 120x68` (16:9 right). *(When `impl/MVLayout2Screen.stacked.json` is volatile bind-mounted, `L_Screen2_DEFAULT_LL` becomes full-width stacked: Screen1 `0,0 240x68` (`3840x1088`) | Screen2 `0,68 240x67` (`3840x1072`)!)*
  - `L_Screen2_LS_LL` (`CPAP_LS`): Screen1 `2,22 160x90` (Large 16:9) | Screen2 `166,47 80x45` (Small 16:9).
  - `L_Screen2_SL_LL` (`CPAP_SL`): Screen1 `2,47 80x45` (Small 16:9) | Screen2 `77,22 160x90` (Large 16:9).
- **Stock PIP (`MVLayoutPIP.json`):**
  - `L_PIP_LS_{TOPLEFT,TOPRIGHT,BOTTOMLEFT,BOTTOMRIGHT}_LL`: Screen1 `0,0 240x135` (full) | Screen2 `71x40` corner overlay.
  - `L_PIP_SL_{TOPLEFT,TOPRIGHT,BOTTOMLEFT,BOTTOMRIGHT}_LL`: Screen2 `0,0 240x135` (full) | Screen1 `71x40` corner overlay.
- **Stock Single-View inside Multi View (`MVLayoutSingleView.json` — NOT `SavedPreview`-compatible):**
  - `L_SINGLEVIEW_Screen1` / `L_SINGLEVIEW_Screen2` omit `"ScreenCount"` (`ScreenType.Invalid == 0`), which causes `MVPreviewRequestControl.ParsingSavedData` (`:209`) and `MakeAllocList` (`:574`) loops bounded by `GetScreenCount()` to skip screens. Therefore `rules.py` rejects `L_SINGLEVIEW_*`; single-PC promotion uses `mode="single_input"` (`TerminateBy`).
- **Stock UltraWide (`UltraWide/MVLayoutUltraWide2Screen.json`):**
  - `L_ULTRAWIDE_SCREEN2_LS_TOP_LL` (`1:0,0 240x68` | `2:68,60.5 119x67`), `L_ULTRAWIDE_SCREEN2_LS_BOTTOM_LL` (`1:0,68 240x68` | `2:60.5,0 119x67`). Note: `VSCountChangeController.cs:781` and `MVPreviewRequestControl.cs:1100-1118` downgrade UltraWide layouts unless `IsGameModeOn()` (single HDMI/DP + app, NOT dual-PBP!).

#### B. Stock External Entry Points (Zero `MSView.dll` Patch Required)
Proven in decompiled code via `/usr/bin/multiscreen.sh` + `NUIApp.cs:111-360` + `ExternalRequestControlFactory.cs:89-125` + `ExternalRequestControl.cs` + `MVPreviewRequestControl.cs` + `MobileRequestControl.cs` (live execution pending Experiment E2a/E2b):

1. **Hot-reconfigure running Multi View (layout + slot order + sources) — `launchstyle=eden LaunchBy=SavedPreview`:**
   - **Critical routing requirement (`NUIApp.cs:293-355`, `LaunchInfo.cs:54`, `ExternalRequestControlFactory.cs:89-105`):**
     - Calling `/usr/bin/app_launcher ... LaunchBy SavedPreview LaunchData '{"index":"<N>"}'` **without** `launchstyle` from a non-Home caller resolves `GetLaunchType()` to `LaunchTypeEnum.Invalid`, causing `LaunchInfo.SetLaunchInfo` to clear the request and `ExternalRequestControlFactory` to silently drop it!
     - Passing `launchstyle appbooting` works only once per session because `IsAppBootingLaunch()` (`NUIApp.cs:482-498`) blocks repeated `appbooting` requests.
     - Passing **`launchstyle eden`** (any non-`background`/non-`appbooting`/non-`preset` value) hits `default: result = 3` (`LaunchTypeEnum.Eden`, `NUIApp.cs:342-344`), which routes directly to `ExternalRequestType.MVPreview` → `MVPreviewRequestControl.ProcessAppControl` on every relaunch!
   - Command pattern:
     `/usr/bin/app_launcher -f com.samsung.tv.multiscreen -u 5001 launchstyle eden LaunchBy SavedPreview LaunchData '{"index":"<N>"}'`
   - Call path when Multi View is **already running** (`MVPreviewRequestControl.ProcessRelaunchCase` `:305-316` → `ProcessRelaunchWithSavedPreview` `:318-352` → `MakeMultiLaunchList` `:423-435` → `ParsingSavedData` `:136-248`):
     - Line 146: **`Singleton<SaveDataManager>.GetInstance().LoadFromFile();`** reloads `/home/owner/apps_rw/com.samsung.tv.multiscreen/shared/trusted/mmosavefile` fresh from disk (`SaveDataManager.cs:920-951`). For special indices (`100`=`recentfile`, `200`=`lastcompositionfile`, `300`=`lastmultisourcefile`; `MVSavedIndex.cs:5-9`), `GetSaveDataByIndex` calls `TryGetData` which reads the respective file directly from disk (`SaveDataManager.cs:630-644`).
     - **Non-clobbering preset slot:** On this Ark (`extracted/layouts/mmosavefile`), index `0` is ALREADY occupied by the owner's saved preset `"My Multi View 1"` (`L_PIP_LS_TOPRIGHT_LL`). Configs therefore default to a dedicated managed slot (`saved_preview_index=1`, `"ArkMicroagentManaged"`), preserving owner presets and requiring a backup of `mmosavefile` before any live write.
     - **Viewer-instance (`sub1`/`sub2`) preservation on swap (`MVPreviewRequestControl.cs:615-705`):** `CheckIfAppAlreadyExistOnTop` matches running apps by `AppID` (`org.tizen.tv-viewer-sub1`/`sub2`). When swapping `Screen1` ↔ `Screen2`, `applist` MUST preserve each source's existing `tv-viewer-subN` `AppID` so `reAllocOrderInitialMap` moves windows across VS zones instead of forcing both sub-viewers to re-source into each other's occupied HDMI ports.
     - Line 323: `CheckIfNeedToStateChange` suppresses redundant transitions if layout + apps match; otherwise line 350 sets `InitialFocus = Screen1` and calls **`StateChangeFacade.RequestRelaunch(launchState)`** (`[UNVERIFIED LIVE — Experiment E2b]`).
2. **Cold-launch Multi View from single-view — `LaunchBy=ExternalLaunch`:**
   - `ExternalRequestControl.ProcessLaunchExteralRequest` (`:97-189`) accepts `MVLaunchData` JSON directly in `LaunchData` (no file write needed; `GetLaunchType` routes `ExternalLaunch` directly to `LaunchTypeEnum.External`, `NUIApp.cs:348`) with `style` (`LayoutId`), `initialFocus` (`"Screen1"`/`"Screen2"`), and `app_list` (`zone_pos`, `app_id`, `source_info.change_source`). Only runs on cold launch (`!isRelaunch`; on relaunch `ExternalRequestControl.ProcessRelaunchCase` only accepts `ExternalAdd`). Note: cold launch (`RequestReason.Init == 0`) triggers `MouseControl.cs:198-204` `UnSetUsbPortUpstream()` (`USB_SWITCH_TIZEN = 0`).
3. **Focus move (live, UI/audio only) — `ExternalRequest=ChangeFocus`:**
   - `ExternalRequestControl.ProcessChangeFocus` (`:357-407`): `ExternalRequest ChangeFocus RequestData '{"ScreenPosition":"Screen1"}'`. Does **not** switch USB.
4. **Incremental toggles & clean exit (live):**
   - `MobileControl=PAP` (`ChangePAPToggle`), `MobileControl=PIP` (`ChangePIPToggle`), `MobileControl=CONTROL_OFF`, `MobileControl=TERMINATE` (`MobileRequestControl.cs:135-169`), or `TerminateBy=microagent` (`NUIApp.cs:217-220`) to exit cleanly back to single-input `3840x2160` (`SAME01D`).
5. **Single-input source selection (when Multi View is off):**
   - `Tizen.TV.Service.SourceList.SourceList.ChangeSource(int sourceType)` (`SourceList.cs:135-156`) or `ISourceControl.SetSource(Source)` (`ISourceControl.cs:9`).

#### C. In-Process `MSView.dll` Facade (Higher-Privilege Escalation Only)
If `SavedPreview` relaunch causes unacceptable black-frame flicker (`withEffector: true` at `StateChangeFacade.cs:966`), OR if Experiment E3 proves direct `UsbDeviceSetUsbSource` desyncs unacceptably with `MSView` Control Mode, an in-process `MSView.dll` patch (proven feasible in C3a/C3b via R2R-stripped pure-IL volatile bind mount) can expose a lightweight local IPC / AppControl handler calling `StateChangeFacade.{ChangeScreenSize, ChangeScreenSwitch, ChangePIPMode, ChangePIPModeOff, ChangePIPScreenSwitch, ChangeToSingleView, RestoreDownFromSingleView, ChangeControlModeOnByAuto, ChangeControlModeOffByChangingViewing}`.

---

### 1.4 Scaler & Compositor Constraints (Impact on Automated Moves)

Live evidence from `sessions/probe2-get-1.out`, `sessions/diag-win-5.out`, `sessions/crop-wide-1.out`, `sessions/diag-win-6.out`, `sessions/crop-half-1.out`, `sessions/diag-win-7.out`:
- In stacked Multi View (`MVLayout2Screen.stacked.json`), `tv-viewer-sub1` HWC `CL` window is `3840x1088+0+0` and `tv-viewer-sub2` CL is `3840x1072+0+1088` (full panel width!).
- Yet `tvvideosink-area` (PID 240 `tvs-daemon`, parented to `tv-viewer-sub1`/`sub2`) is aspect-clamped to `16:9`:
  - Top (`sub1`): `tvvideosink-area` = `1934x1088+953+0` (`1934/1088 = 1.7776`); HWC `VD` `src=1920x1080+0+0` → `dst=1934x1088+953+0`.
  - Bottom (`sub2`): `tvvideosink-area` = `1906x1072+967+1088` (`1906/1072 = 1.7780`); HWC `VD` `src=1920x1080+1920+0` → `dst=1906x1072+967+1088`.
- `IVideoControl` on `Main(1) sub=1` and `sub=2` already reports `picSize=15 (P32x9)`, `CheckPictureSize(P32x9)=False(1)`, `size=0,0,1920x1080(1)`, `src=0,0,1920x1080(1)`, `gbZoom=True(1)`, `gbShare=3 (ZoomSharingAvailable)`.
- Calling `SetCropVideo(dst=3840x1080)` kept HWC `VD` `dst=1934x1088+953+0` and halved HWC `VD` `src` to `0960x1080+0+0` (affine mapping inside the clamped `tvvideosink-area` parent). Calling `SetCropVideo(dst=1920x540)` produced `VD` `dst=1934x0544+953+0` with full `1920x1080` src.

**Concrete architectural consequence:**
- **Moving/swapping/resizing Multi View panes** works cleanly for all 16:9 / asymmetric / PIP / single-view arrangements AND moves panes cleanly into stacked `3840x1088` / `3840x1072` slots.
- **However**, whenever a `3840x1080` or `2560x1080` PC is placed in a **dual-PBP** slot, the microagent MUST explicitly mark the plan with `ScalerFillStatus.SLOT_MOVED_SCALER_CLAMPED_16_9` and never pretend that moving the slot removes the `1934x1088` parent clamp.
- **When only ONE PC has signal (or when a rule exits Multi View for a `3840x2160` or `3840x1080` primary PC):** exiting Multi View (`TerminateBy` / `MobileControl=TERMINATE`) returns the Ark to native single-input mode (`SAME01D`), where full-width `3840x2160@165Hz` and GameBar `32:9`/`21:9` (`avoc_set_wide_gaming` + `ScreenPosManager.SetPos` Top/Middle/Bottom) **do** render natively without the PBP clamp!

---

### 1.5 Ranked Execution Venues

| Rank | Venue | Evidence & Entry Points | Risk / Tradeoffs | Verdict |
| --- | --- | --- | --- | --- |
| **1 (Recommended)** | **Volatile rooted monitor-side `.NET 6` microagent** launched under `/usr/bin/dotnet` in `/tmp/ark-kvm-agent/` | Same proven runtime as `TvsProbe.dll` (`probe-get-1`/`probe2-get-1`, UID 0, SMACK `User`, loads `/usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll` directly). Observes per-`subId` timing via `IAVControl`/`ISourceControl`/`ISignalSubscriber` (unproven live, E1) + `MultiviewAPI` + `vconftool`; actuates layout via stock `/usr/bin/app_launcher` (`launchstyle=eden SavedPreview`/`ExternalLaunch`/`ChangeFocus`/`TerminateBy`); USB mux via D-Bus `BlockManager.UsbDeviceSetUsbSource` ONLY if E3 proves no destructive MSView desync. | **Low risk.** Zero rootfs changes, zero `MSView.dll` patches, trivially killable (`kill` + `rm -rf /tmp/ark-kvm-agent`), vanishes on reboot. Requires volatile root session per boot. Resident signal-callback main loop is new engineering to validate on-device. | **PRIMARY TARGET (observe-first)** |
| **2 (Escalation)** | **In-process `MSView.dll` volatile bind-mount extension** | Proven loadable & executable via pure-IL R2R-stripped dnlib build in C3a/C3b (`impl/g4/`). Direct access to `StateChangeFacade.*` (smooth animated transitions, per-pane `ChangeControlModeOnByAuto(pos)`, zero `mmosavefile` rewrite, synchronized Control-Mode USB switching). | **Medium risk.** Requires restarting `com.samsung.tv.multiscreen.service`, dnlib IL maintenance across firmware updates, higher blast radius if an exception crashes Multi View. | **BACKUP ONLY** (if E2b `SavedPreview` flickers or E3 direct USB mux desyncs) |
| **3 (Hybrid / Supervision)** | **Host-side controller talking to monitor over SDB/`archive-root`** | Proven in `scripts/arkroot.py` / `impl/run_gate.sh`. | **Poor for autonomous loop:** `archive-root` re-stages and tears down per session (multi-second latency), depends on Windows host callback. Good ONLY for staging/starting/stopping Rank 1 and offline replay. | **DEPLOYMENT & TEST HARNESS ONLY** |
| **Rejected** | **Tizen packaged app/service** | Tizen packages require platform-level Samsung signatures (`author-signature.xml`, `uep`/`sfd`) for `internal/default/platform` privileges (`UsbDevice`, `TVService`, `AppManager`). | Blocked by signing/UEP without root; offers no advantage over Rank 1. | **REJECTED** |
| **Rejected** | **Standalone shell + `vconftool` watcher only** | `vconftool` cannot read per-source active resolution/refresh (only `memory/multiscreen/*`, `memory/sysman/*`, `usb_hub*`). | Blind to resolution/aspect/refresh changes. Cannot satisfy objective alone. | **REJECTED (helper only)** |
| **Rejected** | **Network API (`:8001` / `:8002` / `SmartControlService`)** | `notes/02` scanned ports (`8001/8002` discovery/token RC; `SmartControlService` is VirtualGamepad WebSocket only, verified via binary strings). | No per-source timing readback, no Multi View layout API, no USB hub switch API. | **REJECTED** |
| **Rejected** | **Multi Control (`MultiControlApp`/`MultiControlService`/MCF) or `VisualController`** | `MultiControlApp/AppLaunchPreConditions.cs:83-96` refuses Multi View & PC HDMI; `VisualController/MainScreen.cs:123-128` exits (`running_state=conflict`) when MultiScreen is ON. | Mutually exclusive with Multi View by design. | **REJECTED** |

---

### 1.6 Key Findings & Cross-Check Discrepancies Resolved

1. **`IAVControl.GetResolution` + `ISignalSubscriber(SignalResolutionChanged=66)` per `(Profile.Main, subId)`:** API-plausible in `TVService.dll`, `GameBarAPI.cs`, and `AVDataManager.cs`, but **unproven live** (prior `probe2-get-1` only called `IVideoControl.GetSRCSize`, which returned normalized `1920x1080` across all handles). Must pass read-only **E1** before any live reaction logic.
2. **Live `SavedPreview` hot-reconfiguration requires `launchstyle eden`:** `NUIApp.cs:293-355` drops bare `LaunchBy=SavedPreview` from non-Home callers as `LaunchTypeEnum.Invalid`, and `IsAppBootingLaunch` blocks repeated `launchstyle=appbooting`; `launchstyle=eden` routes cleanly to `MVPreviewRequestControl` (`[UNVERIFIED LIVE — Experiment E2b]`).
3. **Stock `ExternalRequest=ChangeFocus` moves UI/audio focus ONLY:** Exits Control Mode and calls `FocusControl.MoveFocus` — never switches USB.
4. **`memory/multiscreen/info.focused_appid` is empty while Multi View is ON:** `MVInfoController.cs:93,153` clears `focused_appid` when `mode=="on"` and writes it only on `SetInfoVconfOff()`. Live focus readback requires `MultiviewAPI.GetFocusedAppid` (Experiment E1).
5. **Direct `UsbDeviceSetUsbSource` (`C4`) vs in-process Control Mode:** Write-only from managed side, unverified live, and out-of-band with `MSView` Control Mode (which resets USB on `RequestReason.Init` cold launches and Control exit, and re-applies on wake). Treated as an unverified candidate with explicit C4 advisory warnings until E1/E3 resolves it.
6. **Input-label PC-mode & Auto-USB gates:** `USBHubControl.cs:118,126` requires `SourceName.Contains("PC")` and `IsUSBSourceSetupAuto` (`usb_source_setup == 0`).
7. **`VisualController` (Flex Move Screen) & `GameBar`:** `VisualController` self-terminates when MultiScreen is ON; `GameBar` drives single-view Game Mode `avoc_set_wide_gaming` + `IVideoControl.SetSize`.
8. **`TVWindowControlAPI.SetXWindowSize` / `SetForeignShell` & `resource-center` D-Bus (`org.tizen.tv.system.resource`):** Cataloged separately for future Problem (c) (`tvvideosink-area` 16:9 clamp) follow-up.

---

## 2. Phase 2 — Microagent Architecture & Safety Contracts

```
┌────────────────────────────────────────────────────────────────────────────┐
│  Ark Gen 2 Monitor-Side Microagent (Dry-Run First; Offline Simulator Ready)│
├────────────────────────────────────────────────────────────────────────────┤
│  Observers (Read-Only)                                                     │
│   ├─ TVS Timing Observer: IAVControl.GetResolution + ISourceControl        │
│   │    + ISignalSubscriber (26/28/29/66/73/82/128/190) [UNVERIFIED LIVE]   │
│   └─ MV/Vconf Observer: MultiviewAPI + memory/multiscreen/{info,state,     │
│        topapplist,current_configuration}, usb_hub1..4_connection,          │
│        memory/sysman/usb_upstream1..4, db/multicontrol/enable              │
├────────────────────────────────────────────────────────────────────────────┤
│  Deterministic Core (Pure State Machine — 100% Offline Testable)           │
│   1. TimingClassifier: (w, h, hz, signal) -> AspectClass + stability tag   │
│   2. DebounceFilter: per-source settle window (default 1500ms; ignores     │
│      transient intermediate GPU mode-sets & brief sync dropouts)           │
│   3. ManualOverrideDetector: compares observed MonitorState against last   │
│      committed signature -> enters cooldown (default 30s) on user changes  │
│   4. RuleEvaluator: maps stable per-PC profiles -> (LayoutPlan, KvmPlan,   │
│      ScalerFillStatus)                                                     │
│   5. Reconciler: diffs desired vs observed MonitorState -> emits minimal   │
│      ordered action list (preserving viewer AppIds on swap & modeling      │
│      MouseControl Init USB reset) or strict NO-OP                          │
├────────────────────────────────────────────────────────────────────────────┤
│  Actuators (Isolated Behind Interfaces — Strictly Dry-Run in This Slice)   │
│   ├─ LayoutActuator: app_launcher (launchstyle eden SavedPreview /         │
│   │    ExternalLaunch / ChangeFocus / TerminateBy; never touches rootfs)   │
│   └─ KvmActuator: UsbDevice.SetUsbSource (BlockManager.UsbDeviceSetUsbSrc) │
│        [UNVERIFIED LIVE; C4 desync/write-only advisory emitted]            │
└────────────────────────────────────────────────────────────────────────────┘
```

### Contracts & Safety Invariants
1. **Inputs & Debounce:**
   - Events: `(timestamp_ms, source_id, signal_state, width, height, refresh_hz, interlaced, sync_lock)` plus `MonitorState` snapshot (separating `slots`, `slot_viewer_apps`, `source_to_viewer_app`, `source_to_sub_id`, and `usb_upstream` / `usb_upstream_known`).
   - A new timing on a source is only promoted to *committed* after holding steady for `debounce_ms` (default `1500 ms`; `no_signal_debounce_ms` default `4000 ms` so transient HDMI/DP renegotiation blackouts during GPU mode switches NEVER collapse the layout!).
   - Explicit intermediate modes (`0x0`, `sync_lock=False`, `SourceState.Setting`) reset/hold the pending timer and **never** trigger a layout change.
2. **Resolution/Aspect-to-Layout & KVM Rule Model (Aligned with `classifier.py` & `rules.py`):**
   - Built-in aspect classes: `no_signal`, `intermediate`, `bios_or_boot` (exact set `{(640,480), (720,400), (800,600), (1024,768), (1280,720), (1280,1024)}`), `standard_16_9` (`1.55 <= w/h <= 1.90`, e.g., `1920x1080`, `2560x1440`), `standard_16_9_4k` (`w >= 3840 && h >= 2160` in 16:9), `ultrawide_21_9` (`2.15 <= w/h <= 2.65`, e.g., `2560x1080`, `3440x1440`), `ultrawide_32_9` (`3.20 <= w/h <= 3.75`, e.g., `3840x1080`, `5120x1440`), `ultrawide_32_9_half` (`w <= 1920 && h <= 600` in 32:9, e.g., `1920x540`), `portrait` (`h > w`), and `other`.
   - Rules match per-PC (`DisplayPort`, `HDMI2`) by `aspect_class` and optional width/height/refresh bounds in priority order to choose:
     - `mode`: `"multiview"` or `"single_input"` (exit MV to single PC)
     - `layout_id`: valid `SavedPreview`-compatible stock or stacked layout ID (`L_Screen2_DEFAULT_LL`, `L_Screen2_LS_LL`, `L_Screen2_SL_LL`, `L_PIP_*_LL`, `L_ULTRAWIDE_SCREEN2_*`; `L_SINGLEVIEW_*` is rejected by `rules.py` because `MVLayoutSingleView.json` omits `ScreenCount`)
     - `slots`: ordered unique source list `[Screen1_source, Screen2_source]`
     - `focus_screen`: `"Screen1"` / `"Screen2"` / `"keep"`
     - `kvm_usb_policy`: `"follow_focus"` / `"explicit:<source>"` / `"tizen"` / `"keep"` (respects `usb_source_setup == 0` Auto flag, `usb_hubN_connection`, `usb_upstreamN`, and `SourceName.Contains("PC")`!)
3. **Current-State Reconciliation & No-Op Suppression:**
   - Computes canonical desired state and diffs against live observed `MonitorState`.
   - If every targeted field already matches observed state (accounting for `MouseControl` `Init` / Control-Terminate USB resets), emits **zero actions** (`reason="already_reconciled"`).
   - Never switches USB upstream when `auto_setup == False` (`usb_source_setup != 0`), when `memory/sysman/usb_upstreamN == 0`, or when the source is not mapped in `usb_hubN_connection`.
4. **Manual Override, Cooldown, Active Control Mode, & Dry-Run Isolation (Never Fight the User):**
   - `commit_applied_plan(plan)` is separated from `step(...)` so unapplied dry-run shadow ticks (`armed=False`, Experiment E4) NEVER pollute `_expected_sig` or trip the rate circuit breaker.
   - If observed `MonitorState` changes to a signature matching neither `_expected_sig` nor `_last_observed_sig`, enters `manual_override` for `manual_override_cooldown_ms` (default `30000 ms`).
   - While Control Mode (`L_CONTROL_*` / `PAM_FN`) or a popup/OSD is active (`respect_active_control_mode=true`, `respect_popup_or_osd=true`), suppresses disruptive layout/focus/USB actions.
5. **Fail-Safe Behavior (Sleep, Disconnect, BIOS/Login, Intermediate Modes):**
   - **Both PCs settled `no_signal`:** Emit **zero** actions (`SUPPRESSED_ALL_NO_SIGNAL`) so the Ark's own 10-second DPMS standby timer (`MVMultiHDMIController.cs:417-439`) puts the panel to sleep cleanly.
   - **One PC sleeps / `no_signal` (> `no_signal_debounce_ms`):** Either promote the remaining active PC (`single_input`) or hold last safe layout depending on config; automatically restore dual-PC layout when the sleeping PC wakes with valid signal (and re-assert desired USB upstream after `ExternalLaunch` `RequestReason.Init` resets USB to Tizen).
   - **BIOS / login / low-res (`640x480`..`1280x1024`):** Default rules keep the booting PC visible in a normal/equal slot and preserve its KVM USB upstream (`preserve_boot_kvm=true`) even across a cold launch so the owner can type BitLocker/BIOS keys.
   - **Intermediate modes / `SourceState.Setting` / `sync_lock=False`:** Held in debounce buffer; zero oscillation.
6. **Dry-Run Observation Mode & Owner-Armed Guard:**
   - Default operating mode (`armed=False`): `DryRunArkActuator` strictly refuses `armed=True` with `RuntimeError`, and `simulator.py` forwards `armed=config.armed` so no offline path can bypass the refusal.
7. **Rollback / Uninstall Path:**
   - Rank 1 microagent lives purely in volatile `/tmp/ark-kvm-agent/` (plus mandatory backup of `mmosavefile` in `/tmp/ark-kvm-agent/mmosavefile.orig` before any preset write in E2b).
   - Rollback = `kill <agent_pid>`, restore original `mmosavefile` if touched and verify SHA-256, `rm -rf /tmp/ark-kvm-agent/`, optional `usb_device_set_usb_source(0)` (Tizen) or cold reboot. Zero rootfs files are ever modified.
8. **Offline vs. Supervised Live Gate Split:**
   - **Exercised offline now:** timing classification, rule matching, debounce/flicker rejection, manual override/cooldown, dry-run shadow-loop safety, sleep/BIOS/both-off fail-safes, real Ark `vconf` (`topapplist`, `current_configuration`, `state`, `info`, USB bitmasks) parsing, viewer-instance swap preservation, and dry-run Tizen command generation.
   - **Requires supervised live gates:** `E1` (read-only timing/focus/D-Bus proof), `E2a` (zero-write `ChangeFocus` + owner Control Mode KVM check), `E2b` (reversible `SavedPreview` with `launchstyle eden` + `mmosavefile` backup/restore), `E3` (reversible `UsbDeviceSetUsbSource` + desync check), `E4` (dry-run live shadow loop).

---

## 3. Phase 4 — Supervised Live-Test Plan (DO NOT EXECUTE IN THIS SLICE)

### Mandatory Precondition 0 — Reconcile Monitor Stock State & Multi Control Preflight
Per `HANDOFF.md §3.1`, the last Probe v2 revert stopped after `p2-rev-stop-1` (`sessions/p2-rev-unjson-1.out/` is empty). Before **any** experiment below:
1. Run read-only `impl/run_gate.sh impl/s-harvest.txt reconcile-check-1` (verifies PID 1 & app mountinfo, stock `MVLayout2Screen.json` sha `d4a4deda...` inode `45849:73739`, stock `MSView.dll` sha `006beb1e...` inode `45849:81766`, and `com.samsung.tv.multiscreen.service` running).
2. If stacked JSON is still mounted or service is stopped, complete `s-unmount` → `s-start` → `s-harvest` and confirm pure stock first.
3. Verify `vconftool get db/multicontrol/enable` is `0` (Off) and leave it untouched (Muse §5.4).

### Single Best Next Supervised Experiment — **E1 (100% Read-Only Timing, Focus & D-Bus Introspection Probe)**
- **Goal:** Prove whether a standalone volatile `.NET` probe (`/usr/bin/dotnet`) can observe **per-source** active resolution, refresh, aspect, and signal state for BOTH PC1 (`DisplayPort`) and PC2 (`HDMI2`) simultaneously in stock Multi View, test `MultiviewAPI.GetFocusedAppid`, AND inspect the exact D-Bus introspection XML for `org.tizen.system.storage` (`BlockManager.UsbDeviceSetUsbSource` and any getter). **Note (GLM A6):** E1 validates **sensing only** — passing E1 does not prove focus actuation, USB switching, or scaler fill.
- **Session type:** Read-only root session (modeled on `impl/s-probe2-get.txt`, zero mounts, zero writes to `/usr`, `/opt`, `vconf`, or `mmosavefile`).
- **Artifacts required (to build & hash-pin in `ARTIFACT_SHA256SUMS` before any live push):**
  - `TvsTimingProbe.dll` (read-only `.NET` tool calling `IAVControl.GetResolution`, `ISourceControl.{GetCurrentSourceInfo,GetSourceState}`, and `IVideoControl.{GetSRCSize,GetSize,GetPictureSize}` across `Main(1) sub=0,1,2,3` + `Profile.PIP`/`Dual` sanity check, `Tizen.TV.Multiview.MultiviewAPI.{GetMode,GetCurrentLayoutId,GetFocusedAppid}`, plus a bounded 20-second `ISignalSubscriber` listen logging `(type, profile, screenId, SignalData)` for `26, 28, 29, 66, 73, 82, 128, 190`).
  - Read-only `dbus-send --system --print-reply --dest=org.tizen.system.storage /Org/Tizen/System/Storage/Block/Manager org.freedesktop.DBus.Introspectable.Introspect` + `vconftool get` of `memory/multiscreen/{info,state,topapplist,current_configuration}`, `db/multicontrol/enable`, `db/source-list/{dp1,hdmi2}-pcmode`, `db/smartmonitor/menu/usb_hub1..4_connection`, `db/menu/connection/external_device_manager/usb_source_setup`, and `memory/sysman/usb_upstream1..4`, paired with one bounded `enlightenment_info` baseline snapshot.
- **Owner actions:**
  1. Open stock 2-screen Multi View (`DP` + `HDMI2`, both PCs awake at known distinct timings, e.g., PC1 `3840x1080@120` or `2560x1080@60`, PC2 `1920x1080@60`).
  2. Run **E1a** (static read) while both PCs are steady.
  3. Run **E1b** (20 s event listen) and change **PC1 only** in Windows Display Settings (`3840x1080@120` → `1920x1080@60`, wait 10 s, switch back); re-run static read at each steady state.
  4. Close Multi View (single-view PC1) and run **E1c** (static read) to measure whether inactive PC2 timing is readable or `None`/`NoSignal` when Multi View is closed.
- **Pass criteria:**
  - `E1a`: `Main(1) sub=1` and `sub=2` return distinct, accurate `(horizontal, vertical, frequency, Source, SourceState.SignalOk)` matching PC1 and PC2 (unlike normalized `GetSRCSize=1920x1080`); `MultiviewAPI.GetFocusedAppid` returns focused sub-viewer; D-Bus introspection confirms exact `UsbDeviceSetUsbSource` arg signature and whether any getter exists.
  - `E1b`: `SignalResolutionChanged(66)` (or `73`/`128`) fires on the exact `screenId` of PC1 only with zero cross-talk on `sub=2`, AND `GetResolution(sub1)` tracks the mode change while `sub2` stays unchanged.
- **Fail / pivot criteria:**
  - If `GetResolution` returns `0x0` or normalized/identical values for `sub=1` and `sub=2` and no per-sub signals fire, **stop active KVM automation** and pivot to probing `libavoc.so` (`avoc_get_picture_resolution_data`) or host-side timing reporting (`QueryDisplayConfig`, Muse O8) before building any actuator.
- **Stop conditions:** Any `tvs-daemon` crash, non-zero Cynara denial, or timeout → stop immediately, harvest report, do not retry blindly.
- **Rollback:** None needed (strictly read-only; temp dir `/tmp/ark-timing-probe.*` auto-cleaned on success).

### Follow-On Supervised Gates (Strictly After E1 Passes)
- **E4-early (Optional Read-Only Shadow Loop):** Once E1 proves the live sensor, the microagent can immediately run in read-only `--dry-run` (`armed=false`) shadow mode for 10 minutes with zero actuation while the owner changes resolutions, sleeps PC2, and uses the Ark Dial, validating debounce, manual-override detection, and Control-Mode suppression before any active experiment.
- **E2a (Zero-File-Write Stock Focus & Owner KVM Verification — Muse §6b):** On stock Multi View with a USB mouse/keyboard on the Ark hub, send `ExternalRequest=ChangeFocus` (`RequestData='{"ScreenPosition":"Screen2"}'`); verify UI focus moves cleanly with no flicker, verify **`ChangeFocus` alone does NOT move USB**, then have the owner manually double-tap/long-press the focused pane to enter Control Mode (confirming live HUB1/HUB3 HID arrival) and press Return/`XF86Exit` (confirming HID returns to Tizen). Zero persistent files written.
- **E2b (Reversible Stock `SavedPreview` Hot-Reconfiguration):** Back up `mmosavefile` to `/tmp/ark-kvm-test/mmosavefile.orig` (record SHA-256), append/update dedicated slot `index=1` (`ArkMicroagentManaged`, preserving owner slot `0` `"My Multi View 1"`), invoke `app_launcher -f com.samsung.tv.multiscreen -u 5001 launchstyle eden LaunchBy SavedPreview LaunchData '{"index":"1"}'` to hot-switch `L_Screen2_DEFAULT_LL` ↔ `L_Screen2_LS_LL` / `L_PIP_LS_TOPRIGHT_LL` and test a slot swap preserving `sub1`/`sub2`; observe latency/flicker (decides Rank 1 `SavedPreview` vs Rank 2 `MSView` patch). Restore exact original `mmosavefile` and verify SHA-256 match.
- **E3 (Reversible Hardware USB Upstream Switch & Desync Check):** With a test USB mouse on the Ark hub and Multi View open, invoke `UsbDeviceSetUsbSource` (`HUB1=1` → `HUB3=3` → `TIZEN=0`) using the exact signature from E1; verify physical HID arrival AND specifically test whether `MSView` input-region/Control-Mode state desyncs or fights the mux (deciding whether direct C4 is safe or Rank 2 in-process Control Mode is required). Stop immediately if USB hub hangs (hard power cycle recovers hardware hub).
- **E4 (Full End-to-End Dry-Run Shadow Validation Before Any `--apply`):** Run Rank 1 microagent in `--dry-run` mode with all E1–E3 verified payloads logged for 10 minutes before ever considering owner-armed actuation.
- **Separate Track for Problem (c) (`3840x1080` Dual-PBP Scaler Fill):** Unchanged from `HANDOFF.md §8` #2 and GLM R1/R2 — read-only pull of `/usr/bin/enlightenment`, `/usr/lib/libvirtualscreen-linker*`, and `tvvideosink` / GStreamer plugin binaries (and optional compositor `-transform` evaluation) to locate what computes `tvvideosink-area` `1934x1088+953+0`.
