# Samsung Odyssey Ark Gen 2 — Project Handoff & Resume Guide

- **Last Updated:** 2026-11-26 (pre-reboot pause checkpoint)
- **Workspace Root:** `/mnt/d/Projects/research/samsung-ark-gen2`
- **Canonical Handoff Location:** `HANDOFF.md` (created alongside `PLAN.md`; no prior handoff document existed)
- **Capture-Card Microagent Status:** **SAFELY PAUSED / INCOMPLETE AT REBOOT** — `NeonCaptureMicroagent` paused after creating ONLY `host-kit/windows/capture-agent/capture_agent/__init__.py` (103 B) and `host-kit/windows/capture-agent/capture_agent/models.py` (6,409 B), with zero edits to existing repo files. The package is incomplete/not runnable, neither file was imported or syntax-checked, and no tests ran. See §9 for the full remaining file list and verification plan.

---

## 1. Executive Summary & Current Bottom Line

### Goal
Display **two stacked `3840x1080` PC views** on a **Samsung Odyssey Ark Gen 2 (`3840x2160`)** — **PC1 on top**, **PC2 on bottom** — filling full panel width (`3840px`), ideally with seamless mouse-over switching (e.g., Deskflow).

### Bottom Line (Verified as of 2026-11-26)
1. **Stacked Multi View geometry works on-device:** Volatile bind-mounting `impl/MVLayout2Screen.stacked.json` over `/usr/apps/com.samsung.tv.multiscreen/res/Layout/ARK/MVLayout2Screen.json` produces two full-width stacked panes (`3840x1088` top, `3840x1072` bottom) cleanly and reversibly, with both stock and patched `MSView.dll`.
2. **Both PC inputs remain horizontally clamped to centered 16:9 subsurfaces (`1934x1088+953+0` and `1906x1072+967+1088`) inside the full-width stacked panes:**
   - **AUL `ratio=32_9` route (`MSView.dll` patch) is CLOSED-FALSIFIED:** `MSView.ratio32.dll` executed cleanly and delivered `ratio=32_9` in live AUL bundles to both `tv-viewer-sub1` and `tv-viewer-sub2`, yet both PC images stayed squeezed into centered 16:9 boxes while PC1 actively scanned out `3840x1080@120Hz` (identity scaling).
   - **Simple `vconf` `memory/avoc/real_gamemode` flip is FALSIFIED in both orders:** flipping after opening Multi View holds `1` with no reprepare or geometry change; flipping before opening is overwritten back to `0` by `avocd` upon Multi View entry.
   - **Probe v2 (`SetCropVideo` A/B + `enlightenment_info` geometry captures) pinpointed the exact active clamp:** TVS logical destination (`0..1920 x 0..1080`) maps **affinely inside** the already 16:9-fitted compositor/videosink parent (`tvvideosink-area`, `1934x1088+953+0` on sub1). Setting `SetCropVideo` `dst=3840x1080` kept HWC `VD` destination clamped at `1934x1088` and halved HWC `VD` source width to `960x1080` (cropping off the right half); setting `dst=1920x540` produced `VD` `1934x544+953+0` with full `1920x1080` source restored. **The clamp is the 16:9-fitted parent `tvvideosink-area` / compositor subsurface transform, not simply "TVS ignores crop/ratio."**
3. **Practical direction & active pivot:** Because native on-TV PBP widening now requires breaking open the compositor/`tvvideosink`/`VirtualScreen` 16:9 fit layer (still unpulled binaries), the owner has pivoted immediate execution toward **PLAN Fallback 1 (PC1-hosted composition)** — specifically a **capture-card / PC1-hosted architecture** with a **resolution-aware capture window microagent** (`host-kit/windows/capture-agent/`, paused mid-scaffold at reboot) plus Deskflow mouse-over switching, while keeping zero-risk read-only binary analysis of Enlightenment/`libvirtualscreen-linker`/`libtvs-tpms` as the highest-value native TV follow-up if desired later.
4. **Owner scope waivers (durable):**
   - Full multi-model review panel before every gate was **waived** by the owner during G4 execution.
   - **G6 unattended cold-boot persistence** is **out of scope** per owner decision.

---

## 2. Owner Goal & Current Accepted Direction

- **Hardware target:** Samsung Odyssey Ark Gen 2 (`3840x2160` native panel, Tizen OS, firmware `T-OSCPCWWC_OS_0090` / `0080` analyzed).
- **Inputs:**
  - **PC1 (top pane):** Windows 11, RTX 3080 Ti, DisplayPort. Exposes Windows monitor ID `SAME01D` (preferred `3840x2160`, active `3840x2160@164.999Hz`) in single-view and `SAME024` (preferred `1920x1080`, CRU-added active `3840x1080@120Hz` identity scaling) in Multi View.
  - **PC2 (bottom pane):** HDMI2.
- **Desired UX:** Two full-width stacked `3840x1080` desktops (PC1 top, PC2 bottom) with seamless vertical mouse-over switching (`impl/deskflow-server.conf`, `impl/deskflow-pc1.ini`).
- **Accepted near-term direction:** **PLAN Fallback 1** — keep the Ark in single-input full `3840x2160` mode (`SAME01D`, full refresh rate, zero TV hacks/risk) driven by PC1, and display PC2 in the bottom `3840x1080` (or dynamically sized) region of PC1 via a capture card (managed by `host-kit/windows/capture-agent/`) or Sunshine/Apollo + Moonlight, paired with Deskflow.
- **Native TV research status:** Paused at a clean diagnostic milestone (root cause narrowed to `tvvideosink-area` / compositor 16:9 parent clamp). Any further on-TV work should begin with **read-only pulls** of Enlightenment / `VirtualScreen` / `tvvideosink` binaries before attempting any new mutation.

---

## 3. Current Monitor & Repository State

> **CRITICAL DISTINCTION:** Separate **durable facts** (verified on disk/binaries) from **volatile TV runtime state** (PIDs, bind mounts, service state, `/tmp` staging dirs, `/run/user/5001` logs) and **unverified revert gaps**.

### 3.1 Monitor State (As of `2026-11-26 10:13 PST` — RECONCILE BEFORE NEXT LIVE TV RUN)
- **IMPORTANT DISCREPANCY VERIFIED FROM ON-DISK SESSION REPORTS:**
  - Every earlier live campaign (`G2`, `C3a`, `C3b`, `exp3` flip test, `probe` v1) completed its full revert sequence and verified **pure stock, zero mounts** in a final `*-rev-harv-1` report (most recently `sessions/probe-rev-harv-1.out/` confirming stock `MVLayout2Screen.json` sha `d4a4dedaf8e269d3e0cfb7480bfc47ec151a74a9e6f9c8c701245c55f4d788db` inode `45849:73739` and stock `MSView.dll` sha `006beb1eb26954f52edaefed07d023cc6336c8098d315316b971d67389490620` inode `45849:81766`).
  - However, for the **final Probe v2 campaign (`2026-11-25 22:03` – `2026-11-26 10:13`)**, the artifacts on disk stop mid-revert:
    1. `sessions/probe2-revert-3.out/report-20261126-101056.json` (**COMPLETED**): `SetDefaultSize` on `Main(1) sub=1` returned `ret=1`, `POST size=0,0,1920x1080(1)`, `PROBE_REVERT_OK`.
    2. `sessions/p2-rev-stop-1.out/report-20261126-101309.json` (**COMPLETED**): Stopped `com.samsung.tv.multiscreen.service`, terminated volatile PID `10610`, confirmed `FINAL_STOPPED_CONFIRMED`.
    3. `sessions/p2-rev-unjson-1.txt` exists (`2026-11-26 10:13:17`), **but `sessions/p2-rev-unjson-1.out/` is EMPTY (0 report files)**, and neither `p2-rev-start-1` nor `p2-rev-harv-1` exists on disk.
  - **Operational implication:**
    - If the **Ark TV itself** has been cold-rebooted (power cycled) since `2026-11-26 10:13`, all volatile `/tmp` bind mounts are automatically gone and the TV is pure stock.
    - If the **Ark TV was NOT cold-rebooted** (only PC1 rebooted), `MVLayout2Screen.stacked.json` may still be bind-mounted and/or `com.samsung.tv.multiscreen.service` may still be stopped/respawned. **First live TV action on resume (if touching the TV at all) MUST be a read-only `s-harvest` check** to confirm mount table (`nsenter -t 1 -m -- mount`), stock JSON/DLL hashes, and service status; if the bind mount remains, finish `s-unmount` -> `s-start` -> `s-harvest`.
- **Durable TV invariants (confirmed across all runs):**
  - Stock `/usr/apps/com.samsung.tv.multiscreen/res/Layout/ARK/MVLayout2Screen.json`: sha256 `d4a4dedaf8e269d3e0cfb7480bfc47ec151a74a9e6f9c8c701245c55f4d788db`, stock dev:ino `45849:73739` (on current firmware image).
  - Stock `/usr/apps/com.samsung.tv.coba.msview/shared/res/MSView.dll`: sha256 `006beb1eb26954f52edaefed07d023cc6336c8098d315316b971d67389490620`, stock dev:ino `45849:81766`.
  - No persistent system files on TV rootfs were ever modified (`system_files_unchanged` in reports; all experiments used volatile `/tmp` bind mounts only).
  - **Volatile residue warning:** `/run/user/5001/ark-g4-marker.log` (written during C3a/C3b noop/ratio tests) stays in `/run` until TV reboot or manual cleanup. Do **not** mistake old marker lines in `s-harvest` output for active patched DLL execution.
  - **Volatile runtime IDs (do NOT hardcode):** Last observed TV boot ID `53eb4d36-9d3d-4eed-b5e8-8dccdefded06` (at `2026-11-26 10:10:54`), MultiScreen PID `10610` (stopped at `10:13:01`), `tvs-daemon` PID `240`, `tv-viewer-sub1`/`sub2` PIDs `12939`/`10725` — all volatile and change across restarts/reboots.

### 3.2 Repository State (As of `2026-11-26 10:31`)
- Host test/build artifacts and SHA-256 manifest `impl/ARTIFACT_SHA256SUMS` (28 entries) are intact and clean.
- `PLAN.md` (`2026-11-24`), `impl/RUNBOOK.md` (updated through Gate row 17 / Probe v2 preparation, `2026-11-25 21:43`), and `impl/g4/RATIO-PLAN.md` (updated through `exp3` flip addendum, `2026-11-25 17:03`) predate the `2026-11-26` Probe v2 execution results (`crop-wide-1`, `diag-win-6`, `probe2-revert-2`, `crop-half-1`, `diag-win-7`, `probe2-revert-3`, `p2-rev-*`). **This `HANDOFF.md` supersedes their live-state sections for the `2026-11-25 22:00` – `2026-11-26 10:13` Probe v2 runs.**
- **Concurrent work (`NeonCaptureMicroagent`):** Safely paused at reboot. Created ONLY `host-kit/windows/capture-agent/capture_agent/__init__.py` (103 B) and `host-kit/windows/capture-agent/capture_agent/models.py` (6,409 B); modified no existing repo files. The package is incomplete/not runnable, neither file was imported or syntax-checked, and no tests ran. Resume implementation under `host-kit/windows/capture-agent/` (see §9).

---

## 4. Architecture & Signal / Compositor Chain (Current Understanding)

### 4.1 End-to-End Pipeline
```
[PC1 DP: 3840x1080@120Hz (SAME024)] ──┐
[PC2 HDMI2]                           ├──► Ark One Connect / AVOC (avocd, libavoc.so)
                                      │      └─ writes memory/avoc/real_gamemode
                                      ▼
                    TVS Daemon (tvs-daemon, libtvs-ext.so, Tizen.TV.Broadcast.TVService.dll)
                      ├─ IVideoControl handles: Main(1) sub=1 (top), Main(1) sub=2 (bottom)
                      ├─ Logical coordinate space: 0..1920 x 0..1080
                      └─ Reports picSize=15 (P32x9), CheckPictureSize(P32x9)=False(1),
                         IsGameBarZoomAvailable=True(1), gbShare=3 (ZoomSharingAvailable)
                                      ▼
                    Video Sink / VirtualScreen Subsurface Tree (owned by tvs-daemon / tv-viewer)
                      ├─ Parent EFL app window: tv-viewer-sub1 (HWC CL: 3840x1088+0+0)
                      │    └─ tvvideosink-area: 1934x1088+953+0  ◄── ACTIVE 16:9 HORIZONTAL CLAMP
                      │         └─ VS::Subsurface (HWC VD): affinely mapped inside tvvideosink-area
                      └─ Parent EFL app window: tv-viewer-sub2 (HWC CL: 3840x1072+0+1088)
                           └─ tvvideosink-area: 1906x1072+967+1088 ◄── ACTIVE 16:9 HORIZONTAL CLAMP
                                └─ VS::Subsurface (HWC VD): affinely mapped inside tvvideosink-area
                                      ▼
                    Enlightenment / Wayland Compositor (/run/wayland-0, HWC mode:1)
                      └─ Display output LVDS-0: 3840x2160 DPMS_ON -> Panel
```

### 4.2 Control Plane (Managed .NET / Tizen App Stack)
- **`com.samsung.tv.multiscreen` (`MultiScreen.dll` hosting `MSView.dll`):** Reads `MVLayout2Screen.json` (`240x135` grid units; top pane `240x68` -> `3840x1088`, bottom pane `240x67` -> `3840x1072`). Launches `org.tizen.tv-viewer-sub1` and `org.tizen.tv-viewer-sub2` via AUL bundles containing `ratio` (`16_9` stock; `32_9` when patched).
- **`tv-viewer` (native EFL binary, `/usr/apps/org.tizen.tv-viewer/bin/tv-viewer`):** Consumes AUL `ratio` for EFL window/banner behavior, **not** to widen the actual `tvvideosink-area` / TVS video destination in PBP mode.
- **`CompSource` / Settings menu path:** Decompiled under `decompiled/CompSource/`; certain source-change flows invoke `CompSource` / `MVPreviewRequestControl` paths that can bypass `MSView` ratio calculation logic.
- **Factory UltraWide vs PBP exclusion:** `ContentMultiHDMIListControl.cs:48-55` excludes UltraWide from PBP support checks; `ExternalRequestControl.cs:409-426` skips UltraWide detection when PBP is active. Starting in single-input 32:9 does not carry into Multi View because `MVPreviewRequestControl.cs:668-684` / `AppLauncher.cs:561-563,609-615` re-derives ratio from destination layout state.

### 4.3 Probe v2 Affine-Clamp Proof (Key Quantitative Evidence)
All four states were captured on the **same stacked layout** (`tv-viewer-sub1` CL `3840x1088+0+0`, `tv-viewer-sub2` CL `3840x1072+0+1088`):

| Step / Session | Operation on `Main(1) sub=1` | TVS `GetSize` | Subsurface `tvvideosink-area` | Subsurface `VS::Subsurface` | HWC `VD` Source -> Dest (`sub1`) | Owner Visual Result |
|---|---|---|---|---|---|---|
| Baseline (`diag-win-5`, `probe2-get-1`) | None (stock `SetDefaultSize`) | `0,0,1920x1080` | `1934x1088 @ 953,0` | `1934x1088 @ 953,0` | `1920x1080+0+0` -> `1934x1088+953+0` | Full PC1 desktop squeezed into centered 16:9 box (~10" black sidebars) |
| Wide crop (`crop-wide-1`, `diag-win-6`) | `SetCropVideo(src=0,0,1920x1080, dst=0,0,3840x1080)` -> `ret=1` | `0,0,3840x1080` | `1934x1088 @ 953,0` (unchanged) | `1934x1088 @ 953,0` (clamped) | **`0960x1080+0+0`** -> `1934x1088+953+0` | No immediate widening; on inspection, **right half of PC1 desktop cropped away** (left half stretched into same 16:9 box) |
| Revert 1 (`probe2-revert-2`) | `SetDefaultSize()` -> `ret=1` | `0,0,1920x1080` | *(restored)* | *(restored)* | *(restored)* | Full squeezed PC1 desktop restored |
| Half-height crop (`crop-half-1`, `diag-win-7`) | `SetCropVideo(src=0,0,1920x1080, dst=0,0,1920x540)` -> `ret=1` | `0,0,1920x540` | `1934x1088 @ 953,0` (unchanged) | **`1934x544 @ 953,0`** | **`1920x1080+0+0`** -> **`1934x0544+953+0`** | Same 16:9 width, image squished/placed in **top half height** (`544 = 1088/2`), full horizontal desktop visible |
| Revert 2 (`probe2-revert-3`) | `SetDefaultSize()` -> `ret=1` | `0,0,1920x1080` | *(restored)* | *(restored)* | *(restored)* | Restored cleanly |

**Geometric deduction:**
- `1934 / 1088 = 1.7776` (exact 16:9), horizontally centered: `953 + 1934 + 953 = 3840`.
- `1906 / 1072 = 1.7780` (exact 16:9), horizontally centered: `967 + 1906 + 967 = 3840`.
- TVS maps its logical `1920x1080` destination rectangle **affinely onto `tvvideosink-area`**. When `dst.w = 3840` (`2x` logical parent width), the downstream compositor/videosink clips `dst` to the parent boundary `1934` and proportionally clips HWC source `1920 -> 960`. When `dst.h = 540` (`0.5x` logical parent height), `VS::Subsurface` shrinks to `544` (`0.5 * 1088`) inside the fixed `1934x1088` `tvvideosink-area`.
- **Conclusion:** Any native fix must widen **`tvvideosink-area`** (and/or the compositor/VirtualScreen subsurface transform feeding HWC `VD`), not merely push TVS `dst.w > 1920`.

### 4.4 Cross-Model Scaler-Ownership Synthesis (Neon, Muse Wonder Max, GLM 5.4 Max)
Three independent investigations analyzed scaler ownership prior to Probe v2; Neon cross-synthesis + live probes settled key points:
- **Agreements:**
  - `MSView.dll` AUL `ratio` does not drive the PBP video destination.
  - TVS operates in a normalized `1920x1080` logical coordinate model regardless of `3840x2160` panel size.
  - `libavoc.so::avoc_get_real_game_mode` (`VA 0x464ea3e4`) directly reads `vconf_get_int("memory/avoc/real_gamemode")` (`0x464ea408`), with `avocd::avocd_ave_set_game_mode` (`0x000aaca0`) as sole writer.
- **Settled / Corrected Disputes:**
  - **MultiHDMI `GetTZTVPictureSize` nullifier:** Analysis identified code paths in MultiHDMI / `libtvs-ext.so` that suppress/override picture-size reporting or gating in multi-input states, explaining why `GetPictureSize` reports `15 (P32x9)` while `CheckPictureSize(P32x9)` simultaneously returns `False (ret=1)` on live `Main sub1/sub2`.
  - **Calling `SetPictureSize(15)` alone is a trap/no-op:** Live `probe-get-1` proved `Main sub1/sub2` **already** hold `picSize=15 (P32x9)` while squeezed, disproving the hypothesis that simply forcing enum `15` would widen the scaler.
  - **Standalone vs in-process TVS IPC:** Live `probe-get-1` & `probe2-*` proved a standalone root `.NET` binary running with `smack=User` passes `TVServiceAPI()` Cynara checks and successfully calls mutating `SetCropVideo`/`SetDefaultSize` (`ret=1`).
  - **Compositor/videosink clamp vs pure TVS ignore:** Probe v2 (`crop-wide-1` + `crop-half-1` + `diag-win-6/7`) refuted "TVS ignores `SetCropVideo`" and proved the affine clamp sits in the `tvvideosink-area` / Enlightenment / `VirtualScreen` (`VS::Subsurface`) layer.
- **Remaining Uncertainties / Open Leads from Cross-Synthesis:**
  - Exact owner of `tvvideosink-area` geometry (`1934x1088+953+0`): is it computed by `tv-viewer` / GStreamer `tvvideosink`, `libvirtualscreen-linker` / `libtvs-tpms`, or an Enlightenment `VirtualScreen` / `transform` policy?
  - **HWC vs GPU composition:** `diag-win-5/6/7` show `HWC mode:1` with `tv-viewer-sub1` on `CL` (Client/GPU) and `VS::Subsurface` on `VD` (Video Direct / hardware video plane, `4096x251655` buffer handle). Whether compositor transforms (`enlightenment_info -transform`) apply to `VD` planes or trigger fallback to `CL`/GPU is untested.
  - **GameBar Zoom path:** `probe2-get-1` showed `gbZoom=True(1)` and `gbShare=3(ZoomSharingAvailable)` on live stacked `Main sub1/sub2` — unexplored as a potential viewport/crop control lever.
  - **Timing `@60 Hz` discriminator:** Whether `60 Hz` vs `120 Hz` / `144 Hz` changes `CheckPictureSize(P32x9)` or `tvvideosink` aspect policy in PBP remains untested.

---

## 5. Chronological Experiment Ledger

| # | Phase / Sessions | Hypothesis | Method | Observed Result | Proved / Disproved |
|---|---|---|---|---|---|
| 1 | Firmware inventory (`notes/01-firmware-inventory.md`, `evidence/*`) | Can firmware `.msd` images be unpacked/modified/flashed? | Analyzed `T-OSCPCWWC_OS_0090.zip` & `0080-OSU` packages, `msd_decrypt.py`, public-key probes | Firmware payloads are encrypted, signed, and verified-boot protected | **Disproved** firmware reflashing as viable route |
| 2 | Root & recon (`notes/02..04`, `sessions/recon-01..10`, `pull-01..03`) | Can we obtain volatile root shell & inspect Multi View binaries? | Used `samsung-tv-root` (`scripts/arkroot.py`), pulled MultiScreen/MSView/TVService assemblies & layouts, decompiled into `decompiled/` | Root shell + tar pulls work reliably; mapped `MVLayout2Screen.json`, `MSView.dll`, `CompMultiScreen`, `ScreenOnScreen` | **Proved** volatile root access & full static visibility into managed stack |
| 3 | G2 plumbing (`g2-*`, `freshz1`, `g2a-ws-1`) | Can we safely bind-mount a modified `MVLayout2Screen.json` without signature failure and revert cleanly? | Staged identical JSON then whitespace-modified JSON via `/tmp/ark-mv.*` + `nsenter -t 1 -m`, stopped/started `com.samsung.tv.multiscreen.service`, verified both PID 1 and app namespaces, reverted | Identical & whitespace cycles 100% passed; owner visual pass; stock inode `45849:73739` restored, zero mounts | **Proved** volatile bind-mount + restart + revert plumbing; **disproved** layout JSON signature checks; uncovered process-pool respawn behavior |
| 4 | G1 baseline & PC1 mode recall (`recon-g1`, Windows `QueryDisplayConfig`) | How do stock PBP and PC1 DisplayPort CRU modes behave across transitions? | Observed stock 2-PC `L_Screen2_DEFAULT_LL` and sampled Windows `QueryDisplayConfig` across Stacked <-> Single (`SAME024` vs `SAME01D`) | PC1 auto-recalls `3840x1080@120Hz` (identity) on `SAME024` and `3840x2160@164.999Hz` on `SAME01D` without watcher | **Proved** PC1 reliably scans out `3840x1080@120Hz` in Multi View; **ruled out** PC1 EDID/Windows scaling as sole cause |
| 5 | G3 stacked layout (`g3a-1`, `g3-stop/start/harv-1`) | Does stacking panes to full width (`240x68`, `240x67`) in `MVLayout2Screen.stacked.json` yield full-width 32:9 PC views? | Bind-mounted `impl/MVLayout2Screen.stacked.json` (`fdbb9575...`), restarted MultiScreen | Two stacked panes appeared top/bottom, but desktops remained squeezed in centered 16:9 boxes (~10" black sidebars) | **Proved** stacked layout geometry works; **disproved** layout-only fix for 32:9 fill |
| 6 | G4 C3a noop DLL (`c3a-*`, 14 sessions) | Does dnlib-resaved, R2R-stripped pure-IL `MSView.noop.dll` load and execute live? | Stripped R2R, inserted marker logging (`/run/user/5001/ark-g4-marker.log`) at S1/S2, bind-mounted, exercised MV, reverted | 14/14 `GATE: MET`; S1 & S2 marker lines written live; reverted cleanly to stock | **Proved** pure-IL managed DLL patching + bind-mount staging works end-to-end |
| 7 | G4 C3b `ratio=32_9` DLL (`c3b-*`, `recon-ratio-3`, 11 sessions) | Does delivering AUL `ratio=32_9` to `tv-viewer-sub1`/`sub2` make PBP render 32:9 full-width? | Bind-mounted stacked JSON + `impl/g4/out/MSView.ratio32.dll` (`6bf0201d...`), verified live `/proc/*/environ` AUL bundles + fullscreen `pattern_3840x1080.png` | 11/11 `GATE: MET`; `recon-ratio-3` proved `ratio=32_9` (`...ADMyXzkA`) delivered to both `sub1` & `sub2`; image stayed squeezed 16:9 | **CLOSED-FALSIFIED** AUL `ratio=32_9` / `MSView.dll` route |
| 8 | Stock scaler A/B (`diag-uw-1` vs `diag-pbp-1`) | What state differs between working single-input 32:9 UltraWide and squeezed 2-PC PBP? | Read-only `s-diag-scaler.txt` on stock UltraWide vs stock PBP | `memory/avoc/real_gamemode`: `1` (UW) vs `0` (PBP); `detection/game`: `0` vs `-1`; `visualcontroller/running_state`: `done` vs `conflict`; `picture_size*` DB keys identical; `dlog` silent | Identified `real_gamemode` divergence and confirmed `dlog` silence |
| 9 | `pull-libavoc-1` disassembly | Is `avoc_get_real_game_mode` backed by `vconf` or internal daemon state? | Pulled `/usr/lib/libavoc.so` (`b35adef2...`) and `/usr/bin/avocd` (`3de17fce...`), disassembled | `avoc_get_real_game_mode` (`0x464ea3e4`) calls `vconf_get_int("memory/avoc/real_gamemode")` directly; sole writer is `avocd::avocd_ave_set_game_mode` (`0x000aaca0`) | **Proved** `real_gamemode` is config-backed (`vconf`), justifying live flip test |
| 10 | Stacked `real_gamemode` flip (`exp3-*`, `flip-gm-1/2`, `diag-win-1..4`, 14 sessions) | Does setting `memory/avoc/real_gamemode=1` (after open or before open) unlock 32:9 scaling? | Stacked JSON + `vconftool set -f -t int memory/avoc/real_gamemode 1` after MV open (`flip-gm-1`) & before MV open (`flip-gm-2`), with `enlightenment_info` captures | 14/14 `GATE: MET`; after-open held `1` with zero geometry change / no reprepare on resize/swap; before-open overwritten to `0` by `avocd` on MV entry; reverted cleanly | **FALSIFIED** simple `vconf` `real_gamemode` flip in both orders; proved `enlightenment_info` works over `/run/wayland-0` |
| 11 | Managed GET-ONLY probe v1 (`probe-get-1`, `probe-*`) | What do live TVS `IVideoControl` getters report during stacked PBP, and does root `.NET` pass Cynara? | Built/ran `impl/g4/probe/out/TvsProbe.dll` (`95f734cd...`) on stacked PBP | `PROBE_RC=0`, Cynara passed (`smack=User`); `Main sub1/sub2` reported `picSize=15 (P32x9)`, `CheckPictureSize(P32x9)=False(1)`, `GetSize=0,0,1920x1080(1)`; reverted cleanly (`probe-rev-harv-1`) | **Proved** standalone managed TVS probe works; **disproved** `SetPictureSize(15)` as standalone fix (already `15`) |
| 12 | Managed Probe v2 `SetCropVideo` A/B (`p2-*`, `diag-win-5/6/7`, `probe2-get-1`, `crop-wide-1`, `crop-half-1`, `probe2-revert-2/3`) | Does `IVideoControl.SetCropVideo` widen `sub1` beyond 16:9, or is TVS affinely clamped inside a 16:9 parent subsurface? | Ran `out2/TvsProbe.dll` (`222876d9...`): `get2`, `crop 3840 1080`, `diag-win-6`, `revert`, `crop 1920 540`, `diag-win-7`, `revert` | `crop 3840 1080` -> `GetSize=3840x1080`, HWC `VD` dst stayed `1934x1088+953+0` while HWC `VD` src halved to `0960x1080` (right half cropped); `crop 1920 540` -> `VD` dst `1934x0544+953+0`, full `1920x1080` src; `gbZoom=True(1)`, `gbShare=3` | **Proved** TVS logical dst maps affinely inside the 16:9-clamped `tvvideosink-area` parent subsurface (`1934x1088`); **partially falsified** standalone `SetCropVideo` widening. *(Note: `p2-rev-*` revert ended mid-sequence on disk — see §3.1!)* |

---

## 6. Dead Ends (Do NOT Repeat)

| Dead End | Why It Is Dead | Evidence Reference |
|---|---|---|
| **Firmware `.msd` mod / reflashing** | Encrypted, signed, verified boot | `notes/01-firmware-inventory.md`, `evidence/public-key-probe-*.txt` |
| **EDID / CRU-only or `1088`/`1072` timing tweaks** | PC1 already delivers `3840x1080@120Hz` identity scaling under `SAME024`; horizontal squeeze is on-TV (`tvvideosink-area` 16:9 clamp). Matching `1088`/`1072` only matters *after* full-width fill works | `impl/RUNBOOK.md` (PC1 mode recall table), `diag-win-5` |
| **`MSView.dll` AUL `ratio=32_9` patch** | `tv-viewer-sub1/sub2` received `ratio=32_9` in live AUL bundles, yet video remained squeezed 16:9; `tv-viewer` uses AUL ratio for EFL window/banner behavior, not video destination width | `impl/g4/RATIO-PLAN.md` (CLOSED-FALSIFIED), `sessions/recon-ratio-3.out/` |
| **`ScreenOnScreen` ratio patch** | Same dead AUL ratio pathway; cannot widen `tvvideosink-area` | `impl/g4/RATIO-PLAN.md` §4.3 |
| **Simple `vconf` `memory/avoc/real_gamemode` flip** | After-open holds `1` with no reprepare/resize; before-open overwritten back to `0` by `avocd` on Multi View entry | `sessions/diag-win-1..4.out/`, `sessions/flip-gm-1,2.out/`, `impl/g4/RATIO-PLAN.md` item 7 |
| **Standalone `IVideoControl.SetPictureSize(15)`** | Live stacked `Main sub1/sub2` *already* report `picSize=15 (P32x9)` while `CheckPictureSize(P32x9)=False(1)` | `sessions/probe-get-1.out/`, `sessions/probe2-get-1.out/` |
| **Standalone `SetCropVideo(dst=3840x1080)`** | Overflows TVS logical `1920x1080` box mapped inside `tvvideosink-area` (`1934x1088`), clamping dst and cropping HWC source to `960x1080` | `sessions/crop-wide-1.out/`, `sessions/diag-win-6.out/` |
| **`dlogutil` as primary runtime oracle** | Mostly silent for MultiScreen/MSView/TVS scaler decisions on stock build | `sessions/diag-uw-1.out/`, `sessions/diag-pbp-1.out/`, `impl/g4/RATIO-PLAN.md` F2 |

---

## 7. Detailed Lessons Learned

### Technical & Build
- **Managed pure-IL DLL staging works:** Rewriting `MSView.dll` with `dnlib`, stripping ReadyToRun (`R2R`) completely, double-building deterministically, and bind-mounting over `/usr/apps/com.samsung.tv.coba.msview/shared/res/MSView.dll` executes cleanly on Tizen `.NET`.
- **Standalone managed TVS probes work from root:** Running `dotnet TvsProbe.dll` under root (`smack=User`) resolves `/usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll`, passes `TVServiceAPI()` Cynara privilege checks, and invokes live `IVideoControl` getters and mutators (`SetCropVideo`, `SetDefaultSize`).
- **`enlightenment_info` is the ground-truth compositor oracle:** Running `env XDG_RUNTIME_DIR=/run WAYLAND_DISPLAY=wayland-0 enlightenment_info` with bounded subcommands (`-topvwins`, `-hwc_wins`, `-subsurface`, `-compobjs`, `-screen_info`, `-connected_clients`, `-transform`) exposes exact HWC `CL`/`VD` source+dest rectangles and the `tv-viewer` -> `tvvideosink-area` -> `VS::Subsurface` tree. Caveat: bare `-wininfo` timed out (`rc=124` in `diag-win-7`) — always bound with `timeout`.
- **`CompSource` / menu bypass:** Some source changes route through `CompSource` rather than `MSView` launch helpers; do not assume `MSView` controls every source transition.
- **Process-pool respawn:** Stopping `com.samsung.tv.multiscreen.service` while Multi View is open can trigger Tizen process-pool respawn into a new worker PID while the systemd unit reports `inactive/dead`.

### Transport, Shell, & Tooling
- **STRICT BACKSLASH-FREE SESSION LINES:** The `arkroot` transport doubles backslashes (`\` -> `\\`). Every session script line in `impl/s-*.txt` MUST be strictly backslash-free POSIX `sh` (no `\n`, no line continuations `\`, no regex `\d` — use character classes like `[.]`, `printf`, etc.). Enforced by `impl/test_shell_gates.py` and `impl/test_shell_gates_msview.py`.
- **WSL2 Windows interop (`WSL_INTEROP`):** Calling Windows executables (`sdb.exe`, PowerShell, `samsung-tv-root`) from WSL2 shells can fail if the `WSL_INTEROP` socket environment variable is missing/stale; use `scripts/win.sh` / explicit `WSL_INTEROP` socket resolution when driving host-kit tools from WSL.
- **Exact gate & hash discipline:** Every live script and binary artifact is pinned in `impl/ARTIFACT_SHA256SUMS`, dispatched through `impl/run_gate.sh`, and machine-checked by `impl/check_report.py` (`GATE: MET`).
- **Stale marker log residue:** `/run/user/5001/ark-g4-marker.log` persists across reverts until TV reboot. Never use its mere presence as proof that a patched DLL is currently loaded; check `/proc/<pid>/root/...` SHA-256 and `dev:ino` in both PID 1 and app mount namespaces.
- **`dlog` silence:** Rely on marker files, `/proc/<pid>/environ` base64 AUL decoding, `vconftool`, `enlightenment_info`, and managed probes instead of `dlogutil`.

### Safety, Revert Choreography, & Evidence Quality
- **Close Multi View physically BEFORE every `s-stop`:** Prevents process-pool race conditions and orphaned sub-viewers.
- **Stage BEFORE stop:** Always stage `/tmp/ark-mv.*` + bind mount before stopping `com.samsung.tv.multiscreen.service`, so any staging failure leaves the live service untouched.
- **Fresh session names ALWAYS:** Never reuse a session name (avoids overwriting/confusing reports and `arkroot` staging state).
- **NEVER retry a dispatched mutator blindly; timeout = UNKNOWN STATE:** If a mutator session times out or drops without a report (like `probe2-revert-1` and `p2-rev-unjson-1`), immediately run a **read-only** state check (`s-harvest` / `probe2-get`) to establish ground truth before issuing another mutator.
- **Proven revert order:** (1) Undo live TVS mutation (`s-probe2-revert`) if used -> (2) Owner closes Multi View -> (3) `s-stop` -> (4) `s-unmount-msview` (if DLL mounted) -> (5) `s-unmount` (if JSON mounted) -> (6) `s-start` -> (7) `s-harvest` verifying stock hashes, stock inodes in PID 1 + app views, and zero bind mounts.
- **Owner/server choreography:** Staging scripts pull payloads over HTTP from a host server (`curl`); confirm server liveness and exact URL/SHA before dispatching, and pair visual checks with deterministic test patterns (`patterns/pattern_3840x1080.png`) and objective `QueryDisplayConfig` / `enlightenment_info` captures.

---

## 8. Ranked Remaining Ideas & Next Steps (Information Gain vs Risk)

| Rank | Idea / Path | Status | Rationale | Prerequisites | Expected Observable Signal | Falsification Criterion | Risk & Rollback | Owner Involvement |
|---|---|---|---|---|---|---|---|---|
| **1** | **PLAN Fallback 1: Capture-card / PC1-hosted composition + capture window microagent (`host-kit/windows/capture-agent/`) + Deskflow** | **ACTIVE / PAUSED AT REBOOT (2 of 19 files scaffolded)** | Zero-TV-risk, immediate delivery of full-width stacked `3840x1080` PC1 + PC2 views on native `3840x2160@165Hz` single-input Ark (`SAME01D`) | Complete remaining 17 files in `host-kit/windows/capture-agent/` + tests (§9); HDMI capture card (4K60 / 3840x1080 capable) from PC2 -> PC1, or Sunshine/Apollo + Moonlight over LAN | PC2 rendered crisp & full-width in bottom `3840x1080` slot on PC1; microagent auto-resizes/repositions on capture resolution/aspect change; Deskflow switches mouse vertically | Unacceptable capture latency, chroma/resolution cap on chosen capture hardware, or viewer window resize breakage | **None on TV.** Rollback = stop capture agent / close viewer | Hardware hookup (HDMI capture card) or Sunshine/Moonlight setup; visual + latency approval |
| **2** | **Read-only pull & static analysis of Enlightenment, `libvirtualscreen-linker*`, `libtvs-tpms*`, `tv-viewer` / `tvvideosink` plugins** | **Evidence-backed next native step (not run)** | Directly answers who computes `tvvideosink-area` (`1934x1088+953+0`) and whether any config/aux-hint/IPC widens it | Reconcile TV revert state first (§3.1); author read-only pull session (`arkroot.py`) | Disassembly/strings locate exact 16:9 fit formula and its inputs (window aspect, `VS::Subsurface` hints, `tvvideosink` properties, or `e_comp_wl` transform rules) | Hardcoded 16:9 geometry inside signed/protected kernel/TEE/scaler blob with no userspace override | **Zero** (read-only tar pull) | None beyond TV powered on & reachable |
| **3** | **Compositor transform / Wayland aux-hint / `tvvideosink` geometry probe** | **Evidence-backed (pending #2)** | If #2 reveals a Wayland aux-hint, Enlightenment transform (`enlightenment_info -transform`), or `tvvideosink`/VirtualScreen property governing `tvvideosink-area`, testing it could widen `1934 -> 3840` without patching native TVS | Findings from #2; confirm whether `enlightenment_info` or a helper can send/modify hint on `tv-viewer-sub1` or `tvvideosink-area` | `diag-win` shows `tvvideosink-area` & `VS::Subsurface` expand from `1934x1088+953+0` to `3840x1088+0+0` with `VD` src `1920x1080` and visual full-width fill | Hint ignored, rejected by Wayland client ownership/SMACK, or compositor still forces 16:9 aspect clamp | **Low** (volatile session; revert by closing MV or rebooting TV) | Open/close Multi View + visual confirmation |
| **4** | **GameBar Zoom / extended `IVideoControl` API probe** | **Evidence-backed lead** (`probe2-get-1` showed `gbZoom=True(1)`, `gbShare=3` on live stacked `sub1/sub2`) | GameBar Zoom / screen-fit APIs on `IVideoControl` may adjust viewport scaling or bypass standard PBP 16:9 fitting | Inspect `decompiled/Tizen.TV.Broadcast.TVService/` for GameBar Zoom & explicit src/dst/screen-fit methods; add reversible probe mode + revert | `diag-win` shows `tvvideosink-area` or HWC `VD` destination widening past `1934px` without halving `VD` src | Same `1934x1088` parent clamp applies or API returns error/no-op in PBP | **Low** (reversible via `SetDefaultSize` / close MV) | Open/close MV + visual check |
| **5** | **Timing discriminator test (`60 Hz` vs `120 Hz` / `144 Hz` on PC1/PC2 in stacked PBP)** | **Speculative / cheap discriminator** | Tests whether PBP `CheckPictureSize(P32x9)=False` or `tvvideosink` aspect fit is gated by high refresh rate (`120 Hz` bandwidth/scaler mode) | Stacked layout active; switch PC1 (and optionally PC2) to `3840x1080@60Hz` (or `144Hz`) and run read-only `probe2-get` + `diag-win` | `CheckPictureSize(P32x9)` flips `True` or `tvvideosink-area` widens at `60 Hz` | `CheckPictureSize` stays `False` and `tvvideosink-area` stays `1934x1088` at `60 Hz` | **Very low** (PC display timing change only) | Change Windows refresh rate + visual check |
| **6** | **Direct `SetCropVideo` runtime helper (paired with parent widening)** | **Partially falsified standalone** (`crop-wide-1` halved HWC src) | Only useful *after* #2/#3/#4 widens `tvvideosink-area`, if TVS still needs explicit crop/dst coordinates or periodic reapplication | Success in #2/#3/#4 widening parent subsurface | Full `3840x1088` dst + `1920x1080` (full-frame) src | N/A until parent clamp is broken | **Low** (volatile helper) | Open/close MV + visual check |
| **7** | **In-process `MSView`-hosted or `tv-viewer`-context probe** | **Conditional** | Standalone root probe already passed TVS Cynara IPC; only needed if a Wayland/EFL/videosink API requires the exact Wayland client connection or app SMACK label of `tv-viewer-sub1` | Proof from #2 that target API requires client-owned Wayland handle or non-root SMACK context | Target call succeeds in-process where standalone root probe got permission/handle denial | Same clamp persists even from `tv-viewer` / `MSView` process context | **Low–Medium** (volatile bind-mounted DLL or LD_PRELOAD wrapper; revert via unmount/reboot) | Open/close MV + visual check |
| **8** | **Native ELF patch / canary (`libtvs-ext.so`, `tvvideosink`, `avocd`, or Enlightenment module)** | **Speculative / high risk** | Last-resort native TV route if #2 proves a single conditional branch enforces the 16:9 PBP clamp with no external toggle | Complete disassembly proof from #2; deterministic binary patch + canary verification; volatile bind mount ONLY | Clamping branch bypassed; `tvvideosink-area` & HWC `VD` render `3840x1088+0+0` full width | Crash, watchdog restart, black screen, or hardware scaler rejects aspect ratio even after bypass | **High operational risk** (daemon crash / black screen until TV hard power cycle; still volatile, never write rootfs) | Physical proximity to power-cycle TV if compositor/TVS hangs |
| **9** | **External hardware multiviewer / video processor** | **Fallback 2 (untested)** | Hardware-only PBP composition outside the TV | Purchase/source dual-4K / 3840x1080 stacked-capable multiviewer | Clean dual-PC stacked `3840x2160` feed into Ark single input | Cost, 60 Hz / latency / lack of 32:9 stacked presets | **None on TV** | Hardware purchase & cabling |

---

## 9. Capture-Card Microagent Status & Intended Contract

- **Current Status (as of `2026-11-26 10:31`):** **SAFELY PAUSED / INCOMPLETE AT REBOOT.**
  - **Created files (ONLY these two; no existing repo files modified):**
    - `host-kit/windows/capture-agent/capture_agent/__init__.py` (103 B)
    - `host-kit/windows/capture-agent/capture_agent/models.py` (6,409 B)
  - **Execution/Verification state:** Package is **incomplete and not runnable**; neither file was imported or syntax-checked, and **no tests ran**.
  - **Chosen design:** stdlib-only Python 3 + Win32 `ctypes`, with Windows launcher scripts matching `host-kit/` conventions.
  - **Remaining intended files under `host-kit/windows/capture-agent/` (in implementation order):**
    1. `capture_agent/config.py`
    2. `capture_agent/layout.py`
    3. `capture_agent/probes.py`
    4. `capture_agent/window_backend.py`
    5. `capture_agent/controller.py`
    6. `capture_agent/logging_utils.py`
    7. `capture_agent/cli.py`
    8. `capture_agent/__main__.py`
    9. `ark_capture_agent.py`
    10. `run-capture-agent.cmd`
    11. `start-agent.ps1`
    12. `stop-agent.ps1`
    13. `config.ark-stacked.example.json`
    14. `simulation.ark-demo.example.json`
    15. `tests/__init__.py`
    16. `tests/test_capture_agent.py`
    17. `README.md`
  - **Planned future verification (none run yet):**
    - `pytest` unit/behavior suite (`tests/test_capture_agent.py`)
    - WSL CLI simulation dry-run (`simulation.ark-demo.example.json`)
    - Read-only Windows host checks via `scripts/win.sh`
- **How It Fits Fallback 1:** In single-input `3840x2160` mode (`SAME01D`), PC1 drives the entire Ark panel at native resolution/refresh and hosts PC2's display inside a borderless capture viewer window (e.g., bottom `3840x1080` slot, or an aspect-appropriate rectangle if PC2 switches modes such as BIOS/16:9/32:9). Paired with Deskflow (`impl/deskflow-server.conf`, `impl/deskflow-pc1.ini`), the owner gets stacked PC1-over-PC2 UX with zero TV modifications.
- **Intended Contract:**
  1. Detect active capture source resolution / aspect ratio (e.g., `3840x1080` 32:9 vs `1920x1080` / `3840x2160` 16:9).
  2. Map detected capture geometry to configured target screen slots/rectangles on PC1's `3840x2160` desktop.
  3. Automatically resize and reposition the capture viewer window to match the mapped rectangle via stdlib Win32 `ctypes`.
  4. Provide **dry-run / simulation mode** for safe host testing without moving live desktop windows.
  5. Enforce **debounce and no-op safety** (avoid redundant Win32 move/resize calls when geometry is unchanged or oscillating during mode switches).

---

## 10. Key Files, Artifacts, Reports, & Hashes

### Primary Documents
- `HANDOFF.md` — **this canonical handoff & resume guide** (`2026-11-26`)
- `PLAN.md` — original gated project plan (`2026-11-24`), including Fallback 1/2 definitions
- `impl/RUNBOOK.md` — operational gate runbook & chronological execution log through Gate row 17 prep (`2026-11-25`)
- `impl/g4/RATIO-PLAN.md` — G4 `MSView.dll` AUL ratio plan + CLOSED-FALSIFIED disposition + `real_gamemode` flip addenda (`2026-11-25`)
- `notes/01-firmware-inventory.md` — firmware encryption/signing/verified-boot proof
- `notes/02-root-attempt.md` — initial rooting attempts & lessons
- `notes/03-root-access-and-live-system.md` — live root access, mounts, services, filesystem layout
- `notes/04-multiview-internals.md` — Multi View layouts, `MSView`, `MultiScreen`, AUL internals

### Host Implementation, Validation, & Tooling
- `host-kit/windows/capture-agent/` — **IN-PROGRESS / PAUSED** capture-card window microagent (`capture_agent/__init__.py` 103 B, `capture_agent/models.py` 6,409 B; 17 remaining files listed in §9)
- `impl/ARTIFACT_SHA256SUMS` — pinned SHA-256 manifest for all 28 live session scripts & staged payloads
- `impl/run_gate.sh` — gate runner enforcing manifest hashes & session dispatch
- `impl/check_report.py` — automated `GATE: MET` report verifier
- `impl/MVLayout2Screen.stacked.json` (`fdbb9575c221e0581c44ad1f10f5f269400c4c27b2cadd4781445e291853cca0`) — proven stacked layout JSON (`impl/build_layout.py`, `impl/validate_layout.py`, `impl/test_validate.py`)
- `impl/s-*.txt` — backslash-free POSIX sh live gate scripts (`s-stage-stacked.txt`, `s-stop.txt`, `s-start.txt`, `s-unmount.txt`, `s-harvest.txt`, `s-stage-msview-noop.txt`, `s-stage-msview-ratio.txt`, `s-unmount-msview.txt`, `s-diag-scaler.txt`, `s-diag-window.txt`, `s-diag-window2.txt`, `s-flip-gamemode.txt`, `s-unflip-gamemode.txt`, `s-probe-get.txt`, `s-probe2-get.txt`, `s-probe2-crop-wide.txt`, `s-probe2-crop-half.txt`, `s-probe2-revert.txt`)
- `impl/test_shell_gates.py`, `impl/test_shell_gates_msview.py` — static shell/backslash/gate unit tests
- `impl/g4/build_patch.py`, `impl/g4/validate_patch.py`, `impl/g4/test_patch.py` — dnlib patch pipeline
- `impl/g4/out/MSView.noop.dll` (`bc5528151e359869c778605c1aa99ffd6319031489303ea2925d4de5050d66a5`)
- `impl/g4/out/MSView.ratio32.dll` (`6bf0201d5220e4fefe283b6a4824cd82104edfc66c676280edf03e4bdec16dd6`)
- `impl/g4/probe/Program.cs`, `impl/g4/probe/TvsProbe.csproj`, `impl/g4/probe/build_probe.py`
  - v1 (`out/TvsProbe.dll`): `95f734cd37aa091d62527853d25538a3438510c1241fb5fd304ab054a1285e1a`
  - v2 (`out2/TvsProbe.dll`): `222876d9ee3a1ace15b685b132816baf00055a2bf85c5e53336896a0c923973f`
  - runtimeconfig (`8ebf1afc4a8bfef5f6a7995da4e039ba5be15d2700e72c19dc308c7a21c01271`)
- `impl/deskflow-server.conf`, `impl/deskflow-pc1.ini` — Deskflow mouse-over switching configs
- `scripts/arkroot.py`, `scripts/arkroot.sh`, `scripts/win.sh`, `scripts/show_report.py`, `scripts/mvlayout_summary.py`
- `patterns/` (`impl/make_patterns.py`) — `pattern_3840x1080.png` visual verification patterns
- `host-tools/cru/` — Custom Resolution Utility (`CRU.exe`) used for PC1 `SAME024` `3840x1080@120Hz`

### Pulled Binaries & Decompiled Sources
- `decompiled/` — `MSView/`, `MultiScreen/`, `CompMultiScreen/`, `CompSource/`, `ScreenOnScreen/`, `Tizen.TV.Broadcast.TVService/`, `Tizen.TV.Multiview/`, `Tizen.TV.Application.Window/`, `MultiViewContent/`, `MultiViewSetupApp/`, `MultiControlApp/`, `MultiControlService/`, `CompSettingMultiControl/`, `Samsung.Tizen.Mcf/`
- `extracted/layouts/` — stock `MVLayout*.json` files (`ARK`, `UltraWide`, `Monitor`, etc.)
- `sessions/pull-libavoc-1.out/extracted/` — pulled `/usr/lib/libavoc.so` (`b35adef2...`) and `/usr/bin/avocd` (`3de17fce...`)
- `sessions/pull-compsource-1.out/extracted/` — pulled `CompSource`
- `sessions/pull-01..03.out/` — pulled Tizen MultiScreen/TVS packages and `/usr/bin/vconftool`

### Decisive Session Reports
- **G2 plumbing:** `sessions/g2a-ws-1.out/`, `sessions/g2-un-1.out/`, `sessions/g2-un-2.out/`
- **G1 & G3 stacked:** `sessions/recon-g1.out/`, `sessions/g3-harv-1.out/`
- **G4 C3a noop:** `sessions/c3a-harv-mark-1,2.out/`, `sessions/c3a-rev-harv-1.out/`
- **G4 C3b ratio32 falsification:** `sessions/recon-ratio-3.out/`, `sessions/c3b-rev-harv-1.out/`
- **Stock UW vs PBP scaler A/B:** `sessions/diag-uw-1.out/`, `sessions/diag-pbp-1.out/`
- **Stacked `real_gamemode` flip falsification:** `sessions/diag-win-1..4.out/`, `sessions/exp3-rev-harv-1.out/`
- **Probe v1 GET-ONLY:** `sessions/probe-get-1.out/`, `sessions/probe-rev-harv-1.out/`
- **Probe v2 `SetCropVideo` A/B & affine-clamp proof:** `sessions/diag-win-5.out/`, `sessions/probe2-get-1.out/`, `sessions/crop-wide-1.out/`, `sessions/diag-win-6.out/`, `sessions/probe2-revert-2.out/`, `sessions/crop-half-1.out/`, `sessions/diag-win-7.out/`, `sessions/probe2-revert-3.out/`
- **Incomplete Probe v2 revert on disk (RECONCILE!):** `sessions/p2-rev-stop-1.out/report-20261126-101309.json` (completed), `sessions/p2-rev-unjson-1.out/` (**empty — 0 reports**)

---

## 11. Safety Invariants & Live-Gate Operating Procedure

1. **Never modify persistent TV rootfs.** All on-TV experiments use volatile `/tmp` staging + `nsenter -t 1 -m -- mount --bind`, cleared automatically on cold TV power cycle.
2. **Never push a live script not pinned in `impl/ARTIFACT_SHA256SUMS` and tested backslash-free.**
3. **Always verify TV state read-only (`s-harvest`) before staging** if any prior run timed out, aborted, or spanned a PC reboot.
4. **Always enforce staging order:**
   `stage (verify dev:ino + sha256) -> owner closes Multi View -> s-stop (confirm FINAL_STOPPED_CONFIRMED) -> s-start -> s-harvest (verify PID 1 + app namespaces)`.
5. **Always enforce revert order:**
   `undo TVS runtime state (s-probe2-revert) -> owner closes Multi View -> s-stop -> s-unmount-msview (if DLL) -> s-unmount (if JSON) -> s-start -> s-harvest (confirm stock hashes/inodes & zero mounts)`.
6. **Unique session names; zero blind retries on mutators.** Timeout = unknown state -> inspect read-only first.

---

## 12. Open Questions & Exact Evidence Needed

1. **Completion & verification of `host-kit/windows/capture-agent/`:**
   - *Evidence needed:* Syntax-check/import existing `__init__.py` (103 B) & `models.py` (6,409 B), implement the remaining 17 planned files listed in §9, then run `pytest`, WSL CLI simulation dry-run, and read-only Windows host checks via `scripts/win.sh`.
2. **Was the Ark TV cold-rebooted or left running after `p2-rev-unjson-1` (`2026-11-26 10:13`)?**
   - *Evidence needed:* Only if resuming live TV work — run one read-only `s-harvest` session to verify `/proc/1/mountinfo` and `com.samsung.tv.multiscreen.service` state.
3. **Which binary computes `tvvideosink-area` (`1934x1088+953+0` / `1906x1072+967+1088`) and enforces the 16:9 aspect clamp in PBP?**
   - *Evidence needed:* Read-only pull & disassembly of Enlightenment compositor binary/modules, `libvirtualscreen-linker*`, `libtvs-tpms*`, `tv-viewer`, and GStreamer `tvvideosink` plugin (Rank #2).
4. **Does `enlightenment_info -transform` or a Wayland aux-hint / GameBar Zoom API widen `tvvideosink-area` or switch HWC `VD` to `3840x1088`?**
   - *Evidence needed:* Static answers from #3, followed by one reversible live probe + `s-diag-window2.txt` capture (Ranks #3–#4).
5. **Does dropping PC1/PC2 to `60 Hz` change `CheckPictureSize(P32x9)` or `tvvideosink-area` in stacked PBP?**
   - *Evidence needed:* Single PC-side refresh change + read-only `probe2-get` + `diag-win` (Rank #5).

---

## 13. Immediate Next Actions on Resume (Priority Order)

1. **Resume and complete `host-kit/windows/capture-agent/`:** Verify the paused scaffold (`capture_agent/__init__.py`, `capture_agent/models.py`), implement the remaining 17 planned files (§9), run `pytest`, WSL CLI simulation dry-run, and read-only Windows host checks via `scripts/win.sh`, then integrate with Deskflow for **Fallback 1**.
2. **If resuming any live Ark TV investigation:**
   - First run a single **read-only `s-harvest`** (fresh session name) to resolve the `2026-11-26 10:13` `p2-rev-unjson-1` gap and verify whether the TV is pure stock (or finish `s-unmount` -> `s-start` -> `s-harvest` if the JSON mount is still live).
   - Next, execute **Rank #2 (read-only binary pull)** of Enlightenment, `libvirtualscreen-linker*`, `libtvs-tpms*`, and `tvvideosink` before designing any new on-TV mutation.

---

## 14. Glossary & Identifier Map

| Identifier | Meaning / Role |
|---|---|
| `SAME01D` / `SAME024` | Windows monitor IDs exposed by Ark on PC1 DP: `SAME01D` = single-view (`3840x2160@165Hz`), `SAME024` = Multi View (`1920x1080` preferred, CRU `3840x1080@120Hz` active) |
| `L_Screen2_DEFAULT_LL` | Stock 2-screen layout state ID in `MVLayout2Screen.json` (modified in `MVLayout2Screen.stacked.json` to full-width stacked `240x68` + `240x67` grid units) |
| `com.samsung.tv.multiscreen` | Tizen MultiScreen systemd service (`MultiScreen.dll` hosting `MSView.dll`); launches `tv-viewer-sub1`/`sub2` |
| `tv-viewer-sub1` / `tv-viewer-sub2` | Native EFL sub-viewer apps for top (`Screen1`) and bottom (`Screen2`) panes; HWC `CL` rects `3840x1088+0+0` & `3840x1072+0+1088` |
| `tvvideosink-area` | Wayland subsurface parent (`1934x1088+953+0` sub1, `1906x1072+967+1088` sub2) owned by `tvs-daemon` (volatile PID `240`) — **the observed 16:9 horizontal clamp** |
| `VS::Subsurface(Parent ...)` | Child VirtualScreen video subsurface on HWC `VD` (Video Direct) plane; maps TVS logical `1920x1080` affinely inside `tvvideosink-area` |
| `HWC CL / VD / DV` | Enlightenment hardware compositor plane types: `CL` = Client/GPU composited UI, `VD` = Video Direct hardware video plane, `DV` = Display/device overlay |
| `Main(1) sub=1,2` | TVS `IVideoControl` handles (`Profile.Main=1`, `PIP=101`, `Dual=201`) corresponding to live PBP sub1/sub2 |
| `PictureSizeType.P32x9` (`15`) | TVS picture-size enum (`P16x9=0`, `P32x9=15`); already `15` on stacked `Main sub1/sub2` while `CheckPictureSize(P32x9)=False(1)` |
| `memory/avoc/real_gamemode` | `vconf` int key read by `libavoc.so::avoc_get_real_game_mode`, written by `avocd::avocd_ave_set_game_mode`; `1` in single-input UW, `0` in PBP |
| `gbZoom` / `gbShare` | `IVideoControl.IsGameBarZoomAvailable` (`True(1)`) & `GetGameBarZoomSharingAvailableType` (`3 = ZoomSharingAvailable`) observed on live stacked `Main sub1/sub2` |
| `LVDS-0` | Enlightenment display output (`3840x2160`, `DPMS_ON`) |
