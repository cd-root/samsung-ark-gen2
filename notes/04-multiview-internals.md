# Multi View and KVM internals, from the running monitor (2026-11-24)

Evidence for `PLAN.md`. Everything here comes from files pulled off the
monitor and read on the PC; nothing on the monitor was changed by this work.

## How this was obtained

- Pulled with `scripts/arkroot.sh` (root session, tar, SHA-256 checked on both
  ends): `sessions/pull-02.out/` (apps, libraries, `/etc`, framework
  assemblies, saved state) and `sessions/pull-03.out/` (TV app API assemblies,
  MSView, tv-viewer, KVM components, menu JSON). Archives extract to a tree
  rooted at `/`.
- Managed (.NET) assemblies were decompiled to C# with ILSpy 8.2
  (`ilspycmd -p`, needs `DOTNET_ROOT=/usr/local/share/dotnet` and
  `DOTNET_ROLL_FORWARD=Major`); copies are in `decompiled/`.
- Layout JSON: `extracted/layouts/`, summarized with
  `scripts/mvlayout_summary.py`.
- Feature configuration databases: `/etc/fconfig/delta/*.db.xz`, read with
  Python's `sqlite3`.
- Decompiled paths keep Samsung's build paths in log calls
  (`/home/abuild/rpmbuild/BUILD/<package>-<version>/...`), which gives package
  names and versions.

## Component map

| Role | Component | Where |
| --- | --- | --- |
| Host app | `com.samsung.tv.multiscreen` 0.1.9 (`MultiScreen.dll`) | `/usr/apps/` |
| Multi View component | `MSView.dll` 1.0.0 (`com.samsung.tv.coba.msview`) | `/usr/apps/` |
| Launcher, state machine, saved data | `Tizen.TV.Service.ScreenOnScreen` 2.0.3 | `/usr/share/dotnet.tizen/tvappapi/` |
| Window API | `Tizen.TV.Application.Window`, `Tizen.TV.Multiview` | `/usr/share/dotnet.tizen/framework/` |
| Sub-window viewer | `org.tizen.tv-viewer` 0.3.6 (native, 7 MB) and `-sub1..6` | `/usr/apps/` |
| Scaler allocation | `resource-center` 0.9 (native) | `/usr/bin/` |
| Setup UI | `com.samsung.tv.multiviewsetupapp` 1.0.4 | `/usr/apps/` |
| Other entry points | `com.samsung.tv.gamebar`, `com.samsung.tv.arkwheel` | `/usr/apps/` |

"Multi Control" (`com.samsung.tv.MultiControlApp`, `MultiControlService`,
`mcf-agent`, `libtzsh_kvm_service`) is a different feature: sharing keyboard,
mouse, drag-and-drop and clipboard with nearby Samsung devices over the
network. It refuses to run while Multi View is on. It is **not** the KVM
switch between Multi View windows.

## Layout system

- Files under `/usr/apps/com.samsung.tv.multiscreen/res/Layout/`: default
  (`MVLayout1..5Screen.json`, `MVLayoutPIP.json`, `MVLayoutControl.json`,
  `MVLayoutSingleView.json`) and variants in `ARK/`, `Reverse/`, `Sero/`,
  `UltraWide/`, `Monitor/`. The five `ARK/MVLayoutNScreen.json` files are
  byte-identical to the default ones.
- Unit grid: 240x135 for a 16:9 landscape screen.
- File selection (`MVLayoutDataManager.GetLayoutList`): if
  `multiview.num_of_views != 2`: `product.is_game_screen_monitor` true → Ark
  lists, else expansion TV lists; if it equals 2: smart monitor → monitor list
  by panel ratio, else TV list.
- Ark landscape list: `ARK/MVLayout1..5Screen.json`,
  `Reverse/ARK/MVLayoutReverse3..5Screen.json`, `MVLayoutPIP.json`,
  `MVLayoutControl.json`, `MVLayoutSingleView.json`,
  `UltraWide/MVLayoutUltraWide1..3Screen.json`.
- Transitions are looked up in `ActionMap`; names must be in
  `LayoutChangeAction` (`decompiled/MSView/MSView.Models.MVLayout/LayoutChangeAction.cs`).
- Identifier meaning is decoded in
  `decompiled/MSView/MSView.Models.MVLayout/MVLayoutStyleJson.cs`.

Two-screen layouts in `ARK/MVLayout2Screen.json` (units, x,y wxh):

| Layout | Window 1 | Window 2 |
| --- | --- | --- |
| `L_Screen2_DEFAULT_LL` | 5,35 120x68 | 121,35 120x68 |
| `L_Screen2_DEFAULT_LP` | 5,35 182x103 | 121,35 58x103 (portrait) |
| `L_Screen2_SL_LL` | 2,47 80x45 | 77,22 160x90 |
| `L_Screen2_LS_LL` | 2,22 160x90 | 166,47 80x45 |

PIP layouts use a 240x135 main window and a 71x40 or 45x80 small window.

Across all 48 layout files, windows wider than 2.4:1 exist only in the
`UltraWide` and `Monitor/MVLayoutMonitor32.json` families, and there always as
a single full-width window. There is no layout with two stacked 32:9 windows.

## Screen ratio passed to sub-windows

`decompiled/ScreenOnScreen/Tizen.TV.ScreenOnScreen.MVLaunchData/MVLauncher.cs`:
`GetScreenRatioValue` returns `32_9` for window 1 when the current or next
state name contains `ULTRAWIDE`, otherwise `16_9`. The value is sent as
app-control extra data `ratio` to the viewer sub-app. `tv-viewer` contains the
strings `16_9`, `32_9` and `is_32_9_mode`; its behaviour was not analyzed.

## KVM auto-switch

`decompiled/MSView/MSView.Controls.Mouse/`:

- `MouseControl.OnChangeStatus`: on entering control mode calls
  `USBHubControl.SetUsbPortUpstream`; on leaving it calls
  `UnSetUsbPortUpstream` (hub back to the monitor).
- `MouseControl.UpdateInputRegion`: in control mode excludes the focused
  window's rectangle from the overlay input region.
- `MouseControl.OnReceived` (event `tizen.system.event.smartmonitor_edge_detect`):
  leaves control mode so another window can be chosen.
- `USBHubControl.GetUsbPortUpstreamConnected`: scans
  `db/smartmonitor/menu/usb_hubN_connection` bit masks against the source list
  `[HDMI1, HDMI2, HDMI3, HDMI4, DisplayPort]`, skipping upstreams whose
  `memory/sysman/usb_upstreamN` is 0 on game-screen monitors.
- `CommonConfig.IsUSBSourceSetupAuto` is true when
  `db/menu/connection/external_device_manager/usb_source_setup` is 0.

Values read on this monitor (`sessions/recon-05.out`): `usb_source_setup` = 0;
hub masks 20, 1, 2, 0; upstream flags 1, 0, 1, 0.

## Settings keys seen in these components

`memory/multiscreen/info`, `state`, `current_configuration`, `ui_mode`,
`num_of_ui_screen`; `memory/mledmultiview/last_focused_source`;
`db/sysman/auto_rotation`; `db/menu/general/smart_features/autorun_multiview_when_rotating`;
`memory/sysman/usb_upstream1..4`; `db/smartmonitor/menu/usb_hub1..4_connection`.
`vconftool get -r` is not supported on this Tizen build, so keys must be read
one by one.

## Feature configuration

`/etc/fconfig/feature-config-app-data.json.xz` lists 292 keys visible to apps
with their allowed values. Values live in `/etc/fconfig/delta/<id>.db.xz`
(16 SQLite files, table `fc_table`, one column per model option, plus a
`fixed` table). Which file and column this unit uses was not identified.
Values that are the same in every file and column include
`4hdmi_multiview.support = false`, `product.product_type = 0`,
`product.auto_source_switching_duration = 10`. Values that differ by column
include `multiview.num_of_views` (2 or 5), `product.is_game_screen_monitor`,
`product.usb_hub_count` (0 or 4) and `multiview.external_input_max_vertical_frequency`
(99 or 120).

## Storage and integrity facts

- `/dev/subroot1` and `/dev/subroot2` are eMMC partitions (major 179, minors
  25 and 26) holding VDFS images whose header records
  `mkfs.vdfs -i -h sha256 -V -s /tmp/Tizen_VDFS_2023.product`.
- Kernel modules loaded include `vdfs4`, `sfd`, `uep`,
  `feature_config_driver`, `tztv_micom`.
- The root agent runs in its own mount namespace; `nsenter` is present.
- The root process label is `User`; `org.tizen.tv-viewer` runs as
  `User::Pkg::org.tizen.tv-viewer`.
- `/mnt/systemrw` (20 MB, writable) holds updater scratch data, not an overlay.

## Actions taken on the monitor

| Session | What | Result |
| --- | --- | --- |
| `probe-02` | Root probe | uid 0; staging cleaned; system files unchanged |
| `recon-01` … `recon-06` | Read-only commands (list, cat, grep, vconf reads, `find`) | Clean |
| `pull-01` | First pull attempt; produced empty archives because the monitor's `tar` rejected the option order; fixed in the driver | Clean |
| `pull-02`, `pull-03` | File pulls (copy out only) | Clean, all digests matched |
| `test-01`, `test-02` | Driver tests with one small pull | Clean |

One mistake to record: in `recon-05` a command ran `feature-config-app`
intending to see its usage. It started a graphical test application, which ran
for 120 seconds until the command timed out and the agent killed it. `recon-06`
confirmed no `feature-config-app` process remained and no staging was left.
The session still ended with staging cleaned and system files unchanged. No
feature value was changed by it as far as observed, but I did not verify the
feature state before and after.

## Tooling notes

- `ilspycmd` 8.2.0.7535 is installed under
  `/var/tmp/samsung-ark-gen2/tools/ilspy` (a newer version needs a newer .NET
  SDK than the 8.0.423 on this machine).
- The root channel doubles backslashes: write `tr "\n" " "`, not `tr '\n' ' '`.
- In `sessions/<name>.pull`, paths may contain shell globs; the driver keeps
  only those that exist before running `tar -cf -`.
