# Plan v3: two stacked 32:9 views with seamless mouse-over switching on the Odyssey Ark Gen 2

Status: **ROUND-2 REVISED, 2026-11-24. Nothing in this plan has been
implemented yet.** Implementation follows this revision; per owner
instruction, **no gate is pushed to the monitor before the review panel has
reviewed that gate's exact artifact** (§6, checkpoints C1–C4), and a final
post-implementation panel (two fresh sessions per model type) reviews the
result.

Review history:

- Round 1 (v1 → v2): Astra (max), Neon (max/xhigh), plus a third review
  originally attributed to Muse Wonder. **Correction:** that third review
  ran on the generic `task` agent, which resolves to
  `antigravity-cli/gemini-4-neon:auto` (`modelRoles.task`) — i.e. a second
  Neon review, not Muse. Fable 5.2 was attempted twice, blocked by
  provider refusals, skipped at the owner's direction.
- Round 2 (v2 → v3): fresh independent full reviews by Neon (xhigh),
  Astra (max), and Muse Wonder Full collaborator (max) via the permanent
  `muse-wonder` agent added to panel routing 2026-11-24
  (`muse-code/muse-wonder-full-1.0-contributor:max`, session-log
  verified). Round 2 re-verified round-1 claims from scratch; several v2
  claims were corrected (§3, §10).

---

## 1. Goal (owner)

Add functionality to the Ark Gen 2 (3840x2160) so that:

- PC 1 fills the top 3840x1080 (32:9), PC 2 the bottom 3840x1080.
- Moving the mouse across the horizontal seam switches keyboard and mouse
  to the other PC **as seamlessly as possible**: no clicks, remote, or
  menus in daily use; minimal latency; cursor lands at matching x.
- Ideally survives reboot/power cycle with zero owner steps.

## 2. Architecture (joint conclusion, two rounds)

**Decouple video from input.** The monitor composites stacked video
(Multi View PBP with a stacked layout); software keyboard/mouse sharing
(Deskflow, or Mouse Without Borders if both PCs are Windows) carries input;
the Ark USB hub is demoted to fixed/BIOS-fallback duty. §4 shows why the
native USB KVM cannot be seamless. This architecture is the joint best
plan *for two native PCs* **iff** the owner accepts the Multi View video
envelope measured at G1 (config ceiling 120 Hz, no VRR/Game Mode in
Multi View [UNVERIFIED external doc + config, to measure]). If not:
Fallback 1 (below).

Fallbacks, in order (qualify in parallel with G0/G1, before G2):

- **Fallback 1 — PC 1 hosts PC 2's pane.** PC 1 drives the Ark natively
  (3840x2160, full panel rate/VRR), PC 2 appears in a borderless bottom
  3840x1080 window via Sunshine/Apollo + Moonlight over wired LAN, or via
  a PCIe HDMI 2.1 capture card (adds BIOS/BitLocker visibility). Exact
  1080+1080, hover-focus switching, native audio mixing, zero monitor
  root. Costs: PC 1 must stay awake; PC 2 gets stream/capture latency.
- **Fallback 2 — video-only external multiviewer** (custom 3840x1080
  top+bottom compositing) + the same software KVM. No KVM-emulation
  premium needed once input is decoupled. Known coordinate-aware boxes
  are 4K60-class (e.g. RGB Spectrum QuadView UHDx KVM, 3840x2160@60 max,
  UNVERIFIED for these timings) — demo/returnable unit mandatory; at a
  >60 Hz floor this fallback does not meet spec.

## 3. What v2 got wrong (round-2 corrections, code-verified)

- **F1 mechanism wording.** Using a Normal layout stands, but the proof is
  `ContentMultiHDMIListControl.cs:48-55` (PBP UI requires
  `IsDevicePBPSupport() && IsNotUltraWideMode()`) + the `LayoutMode`
  derivation in `MVLayoutStyleJson.cs`. `SourcePreviewHandler.cs:181`
  tests the serialized top-app config string, and
  `VSCountChangeController.cs:781` shows PBP blocking the GameBar
  ultrawide *promotion* (reverse direction). No silicon prohibition is
  proved; Normal layout preserves the practical entry path.
- **F2 blast radius + pixel claim.** A fractional `Layout` tree dimension
  fails whole-file deserialisation (`MVLayoutDataManager.cs:313-379`):
  the single try/catch around `layoutList.ForEach` aborts that file **and
  every later file in the list**, while `isALLMVLayoutLoadDone` is still
  set true. "1088+1072 px" is nominal (assumes a 2160-line canvas at
  16 px/unit); the real canvas/unit scale must be read from logs at G1/G3
  — currently UNVERIFIED.
- **`mslog.txt` does not exist by default.** `FSLogger.m_SetLogFile`
  requires `/home/owner/share/filelog` (toggled only via hidden remote
  combo); `recon-05/06` found no such file. All log evidence in this plan
  uses **`dlogutil -d -s MultiScreen`** instead (read-only, no /opt
  writes). Creating the filelog flag would be an /opt write — out of
  scope (§9).
- **O1 downgraded.** `1223.db.xz` decode is verified (76 game-monitor
  columns, all `num_of_views=5`, ext max 120), but which delta file/column
  *this unit* selects at runtime is UNVERIFIED (notes/04). Plan on the Ark
  list (`GetArkLayoutList()` = ArkDefault + ArkPortrait lists,
  `MVLayoutConfig.cs:276-289` — v2's list omitted the portrait/Sero
  entries); confirm consumption via dlogutil at G1 before mounting
  anything.
- **`SWU_AUTO_FLAG=1` is a byte inside the downloaded firmware zip**, not
  a live device setting (notes/01). G0 reads the live auto-update state
  instead of citing it.
- **G4 as written was rejected by all three reviewers** (see G4): the
  ScreenOnScreen patch is unnecessary (Neon: every `LaunchTVViewerApp*`
  caller is in `MSView.dll`, which can always pass a non-empty `ratio`
  past `MVLauncher.cs:706`); there is a **third** ratio site
  (`AppLauncher.cs:504-541` bool overload); `MSView.dll` carries
  **embedded ReadyToRun** code (`ManagedNativeHeader` + `RTR\0`, Astra's
  header inspection) despite having no `.ni.dll`, so IL edits may be
  ignored; the ratio helpers cannot distinguish the stacked overlay from
  stock under the reused LayoutID without an explicit discriminator
  (Muse); and there is no plain pixel rectangle at
  `MVScreenView.cs:530-531` to patch — exact pixels live in FLUX
  (`Layout.GenerateComponentSpec` honours pixel `SizeHeight` only under
  `HeightResizePolicy=Reserved`; `VirtualScreenComponent` offers
  `ManualScreenGeometryUpdate`). G4 is rewritten accordingly and stays
  closed unless G3 produces its specific evidence.
- **Geometry split (exact):** the `Layout` Flex tree defines structure
  and direction; leaf sizes come from `ScreenInfo.Size`
  (`MVLayoutView.cs:235` overwrites leaf parent size from the screen
  view). `ScreenInfo.Position` is dead for placement. G3 edits both
  consistently.
- **`tv-viewer-sub1..4` scoped:** MSView/CompMultiScreen use sub1..4
  (`pbp_hdmi.num_of_port=4`); ScreenOnScreen/tv-viewer retain sub5..6
  definitions. Only two are needed.
- **Hardcoded fallback + load race:** `MVLayoutDefault2Screen` pre-seeds
  `L_Screen2_DEFAULT_LL` (stock FlexH) and `LoadAllMVLayout()` is async
  (`MVLayoutDataManager.cs:74-123, 277-311`); with `multiviewbootfile`
  present, two unlocked concurrent loads can run. "Stock picture after
  mount" therefore proves nothing — G2/G3 assert parsed geometry and
  full layout count in dlogutil.
- **Actual supervisor:** live `ps` (recon-06 CMD 6) shows PID 3364 as an
  `app_launcher -r/-s` wrapper shell, **not** `multiscreenstart.sh`'s
  loop. G0 identifies the real systemd unit/caller; G2 restarts against
  that, not an assumed script.
- **O15 closed by code:** dual-PC monitor audio mixing is disabled twice
  over (`SoundDistributionControl.cs:291-303` false when >1 Dolby-list
  app incl. tv-viewer-subs; `CategoryListControl.cs:309-313` removes the
  menu items in PBP). External/PC-side audio mixing is the default design,
  not an option.
- Citations fixed: model/build provenance is notes/02 + package meta
  (recon-01.log shows `BUILD_ID=…-202607242341`, CPU part `0xd0b`);
  `archive_root.py` cleanup is `:272-282`; e-Manual/165 Hz/HDMI-version
  parse/ESB-documentation claims are external/UNVERIFIED until measured.

## 4. Why native mouse-over KVM cannot be seamless (verified, stands)

Physical USB mux (`USBHubControl.cs:116-145`); Control Mode detaches USB
from Tizen (double-click/long-press entry, `MVScreenView.cs:577-596`);
`smartmonitor_edge_detect` exists only at the MSView receiver in all
pulled binaries (emitter UNVERIFIED; Samsung's ESB manual — external,
UNVERIFIED in-repo — documents dwell **back to the monitor**), and
`MouseControl.OnReceived:216-235` ignores the payload and only exits to
`USB_SWITCH_TIZEN`. Two logical routing hops are code-credible; the
"1–4 s" figure is an unlabelled estimate — G1 measures the real thing.
Sleep of the focused source exits Control Mode
(`MVMultiHDMIController.cs:387-394`); all-sources-no-signal starts a
10 s DPMS timer (`:396-439`).

## 5. Verified facts (scoped)

`LS55CG970NNXGO` / `T-OSCPCWWC-0090-2231.1` / Tizen 9 / Linux 5.4.77
aarch64 / OscarP (notes/02, recon-01.log). Root UID 0 via samsung-tv-root
v0.0.13, volatile (logs/probe-02.log — a past success, not future
availability). `/`,`/prd` VDFS ro, `/opt` rw ~899 MB free, all eMMC —
constraint is **no raw/system-partition writes** (§9). fconfig 1223 game
columns: ext max vfreq 120, sub1 60 Hz cap disabled, `4k_screen_position=1
(ALL)` (app-resource eligibility, **not** proof of two simultaneous
3840-wide external planes), PBP start 1/count 4/layout 3, simultaneous
HDMI RX = 1 (generic; dual-PC runs on the PBP path), `app_booting=true`,
Game Bar screen-ratio config `none` / ultrawide-game-view `false` (so the
stock ultrawide family may not be UI-enterable on this unit — UNVERIFIED
live; G1 does not depend on it). USB auto = 0, masks 20/1/2/0 → upstream1
= HDMI3+DP, upstream3 = HDMI2 (recon-05 CMD 2); KVM code requires
`SourceName.Contains("PC")` at runtime (`USBHubControl.cs`,
`MouseControl.cs:222`) — verify the actual runtime SourceName, not just
the UI device type. Firmware-image route remains excluded.

## 6. Plan (gated; panel checkpoint before every live push)

**Checkpoints (owner instruction):** before G2, G3, G4, and G6 are pushed
to the monitor, the review panel reviews the exact artifact (command
file / JSON diff / DLL diff / host task) — checkpoints **C1** (pre-G2),
**C2** (pre-G3), **C3** (pre-G4), **C4** (pre-G6). A gate does not run
on-monitor without panel sign-off recorded. Read-only recon (G0) and
stock-equipment tests (G1, G5-early) need no checkpoint.

### G0 — Pre-flight (read-only on monitor; settings recorded, reversible)

- Record: working single-source state, USB assignments, audio policy,
  Smart Hub auto-start state, presets; **both PCs' OS/display-server/GPU/
  DPI** (blocks G5 approval); owner profiles: refresh floor (default
  target 120 Hz/pane), exact-1080 vs 1088/1072 tolerance, PC-alone
  requirements, whether zero-step *cold* boot is mandatory or standby-
  wake suffices. **Decision:** floor >120 Hz or VRR/Game Mode required →
  exit to Fallback 1 now (the only route preserving them); floor ≤120 Hz
  → continue. (v2's ">120 Hz → 60 Hz multiviewer" routing was a
  self-contradiction; removed.)
- Wired Ethernet for monitor + both PCs; DHCP reservations/static IPs
  (root auth pins the developer PC's IP, currently 192.0.2.20 monitor
  callbacks; monitor 192.0.2.10); PC 1 firewall Private-network rule.
  Note: Samsung's ESB conditions mention same *wireless* network
  [external doc, UNVERIFIED] — if ESB pairing fails on wired, that's data,
  not a blocker for the software-KVM path.
- Read the live firmware auto-update setting; disable auto-update in the
  menu and block Samsung OTA domains at router/DNS [INFERENCE: menu-off
  alone may not stop forced OTAs]. Owner explicitly accepts the standing
  posture: firmware frozen on 0090, Developer Mode + SDB permanently on a
  trusted LAN segment.
- Do **not** yet change Smart Hub auto-start: turning it off creates
  `multiviewbootfile` (cold-boot stock auto-launch + double-load race).
  Its timing is decided at G3/G6 with eyes open.
- Read runtime `topapplist` SourceName for DP and HDMI2; set input
  name/type until both contain `PC`.
- Disable autorun-Multi-View-on-rotate (recon-05: `auto_rotation=1`);
  monitor stays landscape.
- One read-only root session (`recon-07`, commands in
  `sessions/recon-07.txt`): real multiscreen supervisor
  (`systemctl status`, systemd units), `dlogutil -d -s MultiScreen`
  smoke output, both signature files (`com.samsung.tv.multiscreen.txt`,
  `com.samsung.tv.coba.msview.txt`), `coreclr_env.list` /
  `dotnet_resolving.info`, `which chsmack setfattr getfattr`, SMACK
  labels of target JSON/DLLs + `/tmp` + host process, `/tmp` mount flags
  (noexec?), live SWU auto-update vconf, `multiviewbootfile` presence.

### G5-early — Software-KVM proof on stock equipment (parallel with G0/G1)

Cheapest falsifier of the whole seamless thesis; zero monitor risk.

- Install pinned Deskflow (or MWB, both-Windows only) on the two actual
  PCs; temporary left/right topology on stock displays or stock PBP.
  Directed links only on the shared edge; clipboard **and file transfer
  off** (verified off); TLS fingerprint pairing (Deskflow) / machine
  name + security key (MWB).
- Run the §7 crossing script (subset): lock/unlock both ways, UAC/secure
  prompt, exclusive-fullscreen/raw-input app, taskbar linger at the seam,
  fast reversals, held-modifier release across the seam, LAN drop.
- Design decisions forced here: server PC = the one never allowed to
  sleep (or WoL configured); PC 2 sleep policy = display-sleep only (a
  suspended client cannot be mouse-woken); BIOS path = manual Ark-hub
  switch or independent PC 2 HID (a keyboard on PC 1 cannot become PC 2's
  BIOS keyboard).
- **Kill/re-scope:** if the owner's feel test fails here, stop before any
  mount work.

### G1 — Stock capability baseline (no modification)

1. **Video:** stock Normal PBP `L_Screen2_DEFAULT_LL`, PC 1 DP + PC 2
   HDMI2. Capture EDID mode lists before/during PBP (expect no EDID
   rewrite: `MVEDIDManager` skips AVOC writes on PBP models). Test custom
   3840x1080 @120 then @60 as *data* (stock panes are ~1920 columns —
   cannot judge full-width pixel mapping here). Measure per pane:
   desktop mode vs transmitted active timing, negotiated Hz, chroma,
   unique frames (counter pattern), click-to-photon lag vs single-view,
   and **lag asymmetry between panes** (main vs sub scaler is felt at
   every crossing). Swap PC↔port; test each PC alone, then together.
   Record HDR toggle effect if used.
2. **Audio:** verify single-pane audio selection behaviour (dual mixing
   is code-closed, §3). Decide the external mixing path.
3. **Native input falsification:** single USB mouse on Ark hub; manual
   Control-Mode selection of *each* PC as positive control; then crossing
   tests without ESB, then with ESB properly paired on both PCs (time-box
   half a day). Use the actual stock left/right seam. Record clicks/
   remote needed, dwell, destination cursor position, USB arrival events,
   time to first usable HID. A dwell that meets the §7 budget is not
   automatically a fail.
4. **Runtime proofs (read-only root while PBP runs):** `dlogutil -d -s
   MultiScreen` — confirm `GetLayoutList` consumption of
   `ARK/MVLayout2Screen.json` (closes O1 at runtime), viewer launch
   `ExtraData ratio` per window on cold launch, reuse, and reconnect
   (O2 data), NUI canvas/pixel size lines if logged. Plus
   `memory/multiscreen/{info,state,current_configuration,topapplist}`.

**Kill criteria (rescoped — a specific timing/pair fails, not the
architecture):** no simultaneous lock at pane-native resolutions on any
tried port pair; unusable chroma/lag on either scaler; then Fallback 1/2.
3840x1080 lock in *stacked* panes is a G3 question, not G1.
**Input decision:** native crossing fails §7 → software KVM confirmed
primary (expected); if ESB passes, it re-enters as a candidate, judged by
the same benchmark on the final stack.

### G2 — Plumbing proofs [Checkpoint C1 before running]

1. Stage a byte-identical copy of
   `…/res/Layout/ARK/MVLayout2Screen.json` at `/tmp/ark-mv/` (never the
   root tool's staging dir, which it deletes on exit), mode/owner and
   SMACK label copied from the original as measured in G0. Copying the
   label onto our own staged file is permitted; weakening system policy
   is not (§9).
2. `nsenter -t 1 -m -- mount --bind` over the original. Prove visibility
   in the **app's** mount namespace (not only PID 1's): consumer dev/ino
   matches the staged file; UID 5001 reads it.
3. Clean stock restart against the **real supervisor found in G0**:
   new PID **and** start time, UID 5001, original SMACK label, and
   dlogutil shows the layout load completing with full layout count and
   our file parsed (not the hardcoded default). Stock Multi View session
   functions in the foreground.
4. Whitespace-only canary: same cycle; detects signature/integrity
   enforcement on JSON open and confirms no silent fallback. (A JSON
   canary does **not** prove DLL acceptance — that's G4's own test.)
5. Revert (§6 Revert) and verify stock.

**Kill:** mount denied/invisible to the app, restart not clean, canary
rejected, or parsed-geometry assertion fails → stop the overlay route.

### G3 — Stacked layout, data-only [Checkpoint C2 before running]

Target `ARK/MVLayout2Screen.json` → `L_Screen2_DEFAULT_LL` **in place**
(artifact: `impl/MVLayout2Screen.stacked.json` + diff, validated
host-side by `impl/validate_layout.py`: exact C# JSON types, offline
deserialize check, ActionMap targets resolved with Samsung's suffix
resolver — 5/16 stock values have no literal key and must not fail
validation).

Edits vs stock (minimal): root `LayoutTypes` FlexH→**FlexV**; children
`W:240,H:68` + `W:240,H:67` (int); `ScreenInfo1 {0,0}/{240,68}`,
`ScreenInfo2 {0,68}/{240,67}`; MiniMap sizes per UltraWide precedent;
**`ScreenSizeType` stays `Medium`** (Large changes size-action
semantics); `LayoutID`, `LegacyStyle`, `ScreenCount`, and **all 16
ActionMap entries unchanged** (incl. `Screen*_ToControl`,
`Device_Rotate`, and the size actions — removing resize-escape actions
is a separate explicit owner decision, default no).

Known quirk, decided at this gate: remote D-pad focus uses the stock
Left/Right map even though panes are stacked (`MVLayoutFocusMap.cs:10-32`)
— accept and document (Left/Right moves between stacked panes), or add a
focus-map patch to G4 scope.

Trial: G2 procedure; **wait for load-complete in dlogutil** before
opening Multi View (kills the hardcoded-default race); assert loaded
geometry from logs. Enter 2-screen PBP (DP top, HDMI2 bottom). Measure:
rendered pixel rects, border/checkerboard at y=0/seam/2159, `ratio=16_9`
behaviour (O2 verdict), Hz/lag/chroma per pane and swapped, scaler
behaviour (two simultaneous full-width external panes have **no stock
precedent** — this is the top video risk), PC sleep/reconnect, and
**DPMS/standby wake survival** (volatile mounts should survive standby —
the daily path must not need SDB). Decide Smart Hub auto-start timing
here based on observed standby behaviour. Revert, verify stock — then
**re-apply deliberately for the G5-final integration benchmark** (v2
reverted before its own end-to-end test; fixed).

**Branches:**
- **3A′ (preferred success):** panes render 68/67 units and PCs are set
  to matching custom desktops **3840x1088 (top) + 3840x1072 (bottom)**
  (or whatever exact pixel heights dlogutil/patterns prove) → 1:1 pixel
  mapping, perfect text, zero code patch. Cost: ±8 lines vs the 1080
  spec — owner accepts explicitly after seeing it. Deskflow topology
  uses the two real heights.
- **3A:** 3840x1080 scaled into the panes and the owner passes it on text
  after seeing 3A′ — documented choice, not a silent relaxation.
- **3B:** `ratio`-caused letterbox/stretch proven from launch logs → G4
  (aspect only). Exact 1080+1080 demanded after 3A′ seen → G4
  (geometry investigation, unpromised).
- **3C:** crash / dual full-width scaler refusal → revert, capture
  dlogutil, Fallback 1/2.

### G4 — Conditional code patch, MSView.dll only [Checkpoint C3; closed unless 3B]

Preconditions, all mandatory: causal diagnosis from G3 launch logs (the
actual final ratio request per viewer on cold launch, reuse, reconnect);
a **no-op round-trip load test** proving a bind-mounted rebuilt
`MSView.dll` loads *and executes* (marker log line) despite embedded
R2R and `uep`/`sfd`; decompile-diff proving a minimal change. **Zero
changes to `Tizen.TV.Service.ScreenOnScreen.dll` or any `.ni.dll`.**

- *Aspect:* in MSView, always pass a non-empty ratio so
  `MVLauncher.cs:706` never falls back to ScreenOnScreen's helper; key
  `"32_9"` for both positions on an explicit discriminator
  (`state.Name == "L_Screen2_DEFAULT_LL"` **plus** stacked-geometry
  check, so stock side-by-side after revert is unaffected); audit all
  three ratio sites (`AppLauncher.cs:431-453, 473-502, 504-541, 609-622`)
  and the no-ratio relaunch path (`MVMultiHDMIController.cs:199-271`).
- *Geometry (investigation, not a promise):* FLUX honours pixel heights
  under `HeightResizePolicy=Reserved` (+ rearrange off) or via
  `VirtualScreenComponent.ManualScreenGeometryUpdate`; an exact half is
  representable at that interface (e.g. on a 1920x1080 logical canvas).
  Any patch must also handle `MVLayoutView.cs:235` (parent-size
  overwrite) and `MVScreenView.UpdateParentLayout`'s size+1 write-back,
  and prove stable final rects in logs + patterns. If the image path or
  scaler refuses, revert; 3A′ stands as the delivered geometry.

### G5-final — Integration benchmark on the assembled stack

Assemble deliberately: G3 (or G4) overlay applied, PCs at the chosen
resolutions, Deskflow/MWB switched to vertical topology (PC 1 top,
PC 2 bottom, directed links `top.down`/`bottom.up` only; MWB: single-row
off, one column in the 2x2 matrix, wrap off), external audio mixing live.
Seam ergonomics configured: PC 1 taskbar off the seam (top/auto-hide),
dead corners / switch corners tuned against close-button overshoot,
matched DPI or verified fractional-x mapping, mouse polling capped if
jitter observed, lock/jump hotkeys for fullscreen. Run the full §7
suite on **this** system. Then hot-revert and cold-boot stock checks
(including settings, services, local input — not just file hashes).

### G6 — Persistence [Checkpoint C4; separate owner approval]

- **Split the two survivals:** daily = DPMS/Standby wake (mounts
  resident, zero SDB, zero actions — proven at G3/G5); cold power cycle
  = re-apply needed, and requires PC 1 awake. §7's zero-action promise
  applies to standby wake; cold boot gets its own explicit criteria.
  "PC 1 asleep at cold boot" cannot self-apply — state it, don't hide
  it.
- Save the stacked composition **via the stock UI** as preset index 0
  (no manual `mmosavefile` edit, §9). Launch line replicates
  `multiscreen.sh`'s form with the saved index:
  `app_launcher -f com.samsung.tv.multiscreen -u 5001
  __K_EX_FORCE_BOOST enable launchstyle appbooting LaunchBy SavedPreview
  LaunchData '{"index":"0"}'` — sequenced after mount+restart+load-
  complete, and after cleanly stopping any stock session the boot
  sentinel auto-launched (decide `multiviewbootfile` handling explicitly
  from G0/G3 observations).
- Stage 1 supervised one-click apply. Stage 2 unattended **only** after
  5/5 cold starts **on the unattended path** + 72 h incl. PC 1 offline,
  one forced GPU-mode reset, one update-prompt encounter. Unattended
  mechanism must keep an independent **disarmed state surviving monitor
  reboot**: no re-arm after failure or owner recovery (a healthy stock
  boot is *not* permission to reapply), refusal on changed firmware
  build, single-shot per boot-id, failure notification, one-command
  disable. Rollback order: disable host task first, then unmount.
  If this cannot be made safe, ship the supervised profile explicitly.

### Revert (every live gate)

Hot: unmount each bind in PID 1's namespace → remove `/tmp/ark-mv` →
restart via the real supervisor → verify no mounts, stock `sha256sum`
on every touched path, stock layout session works, dlogutil clean.
Cold: power-cycle — volatile mounts vanish. Neither revert touches
persistent user settings changed along the way (presets, USB
assignments, OTA setting, PC-side services/custom resolutions) — G0's
record is the restore reference. The root tool's cleanup report is not
restoration evidence.

## 7. Acceptance criteria (measured on the assembled system)

- **Geometry:** columns 0–3839 both panes; rows exactly as designed
  (1080+1080, or the owner-signed 3A′ heights); 1 px border + checker-
  board close-up; no bars/crop/repeated seam line. Loaded geometry
  asserted from dlogutil, not pixels alone.
- **Crossing:** 100 crossings (x = 1/25/50/75/99%, both directions,
  fast/slow/diagonal, drag + button-up, held modifiers): 100/100 correct
  host, zero clicks, zero wrong-host keys, zero stuck modifiers.
  Latency measured **from seam crossing** to first visible destination
  cursor (and separately to first usable keystroke): p95 ≤ 100 ms,
  worst ≤ 200 ms including any dwell (240 fps camera + known-velocity
  fixture). Landing tolerance stated in px **and** % of width; mixed-DPI
  is a separate profile from 100%-scaling. Outer-edge negative controls
  included.
- **Video:** unique frames/pane over 10 s (single camera framing both
  panes); 30 click-to-photon trials/pane vs single-view; lag asymmetry
  reported; chroma/format per pane at the chosen profile.
- **Daily:** standby wake (zero actions, correct pair/order/input/audio),
  PC1-only / PC2-only sleep, both asleep past the 10 s DPMS timer,
  monitor-first / PC-first / delayed-network starts, 10 sleep/reconnect
  cycles per PC, lock/UAC, fullscreen capture, LAN drop and recovery,
  GPU mode reset, 72 h recheck. **Cold-boot criteria stated separately**
  per G6 stage.
- **Reversibility:** hot revert + cold boot verified stock incl.
  settings/services/local input.

## 8. Open questions (updated)

| # | Question | Status / where answered |
| --- | --- | --- |
| O1 | Runtime layout list/column | UNVERIFIED until G1 dlogutil consumption proof |
| O2 | `ratio` effect in tv-viewer (`is_32_9_mode`, `ratiofit`) | G1/G3 launch logs + patterns; causal proof gates G4 |
| O3 | UI entry | Normal PBP entry (G1); ultrawide family may be non-enterable on this unit (fconfig) — not depended on |
| O4 | Focus/`edge_detect` | Code-closed for PC→PC handoff; ESB falsified/confirmed at G1; wrong-axis D-pad decided at G3 |
| O5 | `ToPAP` | Closed: single enum occurrence in all decompiled code; no evidenced entry |
| O6 | Supervisor/restart | G0 recon-07 identifies; G2 proves |
| O7 | R2R/load acceptance (ScreenOnScreen `.ni.dll`, MSView embedded R2R) | G4 no-op load+execute test only |
| O8 | Bind mount visibility to sandboxed app under SMACK | G2 canary (labels measured at G0) |
| O9 | Developer Mode/SDB longevity | G6 soak; one post-reboot SDB failure already observed (notes/03) |
| O10 | Refresh/VRR envelope | Config ceiling 120 Hz; G1 measures; G0 owner decision routes >120 Hz/VRR to Fallback 1 |
| O11 | Dual full-width scaler + custom-timing EDID acceptance | G1 partial (timings), G3 decisive (full-width) |
| O12 | Pixel heights actually rendered (canvas scale) | G1/G3 dlogutil + patterns; drives 3A′ resolutions |
| O13 | Signature enforcement (JSON open vs app/DLL launch) | G2 JSON canary; G4 separate DLL load test |
| O14 | `multiviewbootfile` timing/boot race + standby survival | Observed G0/G3; decided G3/G6 |
| O15 | Dual audio | **Closed by code**: disabled for dual-PC PBP; external mixing is the design |

## 9. Risks and exclusions

Risks: volatility; SDB/Developer-Mode fragility (observed); expected
blast radius is Multi View (single-source-unaffected is unproven — keep
remote + independent inputs ready, expendable HID only on the switched
hub); permanent firmware freeze + LAN-exposed SDB posture; custom
resolutions reset by GPU driver updates; "cannot brick" not claimed.

Excluded without separate review: raw eMMC / system-partition writes;
firmware building/flashing; disabling UEP/SMACK/integrity enforcement
(a G2 denial stops the route); modifying stored `/opt` files incl.
`mmosavefile` (UI-saved presets and files normal Multi View use updates
are fine; creating the FSLogger filelog flag is therefore also out);
on-monitor persistence/boot hooks; unattended persistence before G6
criteria.

## 10. Dissent log (round 2)

1. **Fallback ordering.** Astra: qualify a returnable external compositor
   before G2. Neon: PC1-hosted Moonlight/capture is Fallback 1, video-
   only multiviewer Fallback 2, KVM boxes deprioritised. **Resolved:**
   Neon's ordering (decoupling removes the KVM premium; Fallback 1 is
   the only >120 Hz/VRR route), with Astra's timing (qualification
   research in parallel with G0/G1, before G2 money/effort).
2. **G4 feasibility.** Muse: exact-1080 patch infeasible as described.
   Neon/Astra: a FLUX pixel mechanism exists (Reserved policy /
   ManualScreenGeometryUpdate; exact half representable at the
   interface). **Resolved:** G4-geometry is an unpromised investigation
   behind 3B evidence; 3A′ (custom 1088/1072 desktops, Muse) is the
   preferred zero-patch exact-1:1 outcome tried first.
3. **MSView code form.** Neon: "no `.ni.dll`, patch IL freely." Astra:
   embedded R2R in the DLL itself. **Resolved:** Astra's fact governs —
   no-op load **and execute** proof (marker log) is a G4 precondition.
4. **Overall verdicts.** Muse: v2 architecture best, conditional.
   Astra/Neon: "No" to v2 *as written*. No substantive conflict: all
   three keep the same core architecture once §3/§6 corrections are
   applied; v3 is that corrected plan.
5. Round-1 §10 items 1–6: resolutions stand except as amended in §3
   (F1 rationale, O1 certainty, exactness now has the 3A′ route).
