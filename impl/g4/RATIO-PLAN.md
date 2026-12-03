# Plan v2: send ratio `32_9` (not `16_9`) to both viewers in the stacked layout

Status: **REVISED after Neon (max) BLOCK review, 2026-11-25** (agent
`NeonRatioPlanReview`, findings F1–F10; driver spot-verified F1/F2/F5/F6 and
the S3/S5 caller audit against `decompiled/` + `sessions/recon-g1.out`).
**Execution status (2026-11-25): CLOSED-FALSIFIED after live C3b.** Phase 0
(`recon-ratio-2`, 3B PASS: both live
viewers receive `ratio=16_9`; `CompSource` pulled and audited), Phase 1 (host
build + validation), and **Phase 2 / Checkpoint C3a** (14 sessions `c3a-*`, all
`GATE: MET`: pure-IL R2R-stripped `MSView.noop.dll` loaded, executed S2 + S1
into `/run/user/5001/ark-g4-marker.log`, and fully reverted to stock PID `21199`)
passed (Phase 0b skipped; full panel waived by owner; Neon impl review approved
host artifacts; G6 unattended cold-boot persistence removed by owner decision).
**Phase 3 / Checkpoint C3b** (11 sessions, `11/11` `GATE: MET`, zero errors/timeouts)
proved via `recon-ratio-3` that patched `MSView.ratio32.dll` (inode `2090893`)
delivered `ratio=32_9` in live AUL launch bundles to both `sub1` (PID `26257`,
DisplayPort) and `sub2` (PID `16472`, HDMI2) from MultiScreen PID `23890`, yet
fullscreen `patterns/pattern_3840x1080.png` remained centered/squeezed into a
16:9 box while PC1 Windows reported Desktop `3840x1080`, Active signal
`3840x1080`, `120 Hz` (indicating the native PBP sub-viewer scaler ignores the
AppControl `ratio` extra for external PBP sources, or at minimum does not use
it to fill the pane). Extended exercises and Phase 3b discriminator regression
were **skipped** under the falsified branch (`CompSource`/S6 moot for this
route), and the device was fully reverted to stock (PID `31085` ticks `20523110`,
zero mounts; see `impl/RUNBOOK.md` row 11). **No further G4 aspect work is
planned; PLAN Fallback 1 is a separate future owner decision (not started).**

## 1. Objective and non-goals

Objective: when (and only when) the stacked `L_Screen2_DEFAULT_LL` overlay is
active, `MSView.dll` sends AppControl extra `ratio=32_9` to the tv-viewer for
**both** panes (Screen1 = top = `tv-viewer-sub1`, Screen2 = bottom =
`tv-viewer-sub2`), so the viewer scales each 3840×1080-class input to the
full 240-unit pane width instead of pillarboxing it as 16:9.

Non-goals: exact 1080+1080 pixel geometry (separate G4-geometry
investigation, unpromised); any change to
`Tizen.TV.Service.ScreenOnScreen.dll` or any `.ni.dll`; PC timing changes
(PC1 stays 3840×1080@120 per the RUNBOOK custom-timing decision until the
pane fills); persistence (G6); firmware-zip modification or flashing
(rejected in §8).

## 2. How the ratio is decided today (verified in `decompiled/`, Neon-audited)

The viewer never sees pane dimensions. It receives a string extra
(`EXTRADATA_RATIO_KEY = "ratio"`, values `"16_9"` / `"32_9"`) on the AppControl
launch request. Every decision site defaults to `16_9` and yields `32_9` only
for **Screen1 in UltraWide mode** — never for a Normal-mode 2-screen layout,
which is what the stacked overlay deliberately reuses (PLAN §3 F1). Caller
audit below is complete for `decompiled/` (all 12 assemblies grepped by Neon)
plus binary string scans of unpulled pulled-tree DLLs; `CompSource` (row X)
was pulled and audited in Phase 0 (`decompiled/CompSource`).

| # | Site (`MSView.dll` unless noted) | Behaviour today |
|---|---|---|
| S1 | `AppLauncher.GetScreenRatioValue(state, pos)` (`AppLauncher.cs:609-622`) | `32_9` iff `pos == Screen1 && state.IsUltraWideMode()` (`LayoutMode == UltraWide`, `MVState.cs:70-73`); else `16_9`. Dereferences `state` unguarded |
| S2 | `AppLauncher.LaunchTVViewerAppWithSourceInfo` (`:432-471`) | Computes ratio via S1 **only** when `isRelaunchCase` (against `VirtualScreenContext.LaunchState`); otherwise passes `string.Empty` down. `LaunchState` is cached at singleton construction from `GetMVDefaultLayout()` (`VirtualScreenContext.cs:260`) and is **not** updated on AddScreen/RemoveScreen/LiveTVPreview request reasons — it can be stale or the pre-load hardcoded FlexH default |
| S3 | `LaunchTVViewerAppWithRatioInfo(appID, Source, bool)` (`:504-541`) | Sends the bool directly. **Audit complete:** single caller `VSCountChangeController.CheckIfRequiredRatioInformationDelivery` (`:580-594`, call at `:591`) targeting `"org.tizen.tv-viewer"`. Unreachable for dual-PC DP/HDMI2 (`IsTvHdmiSeparationSupport == true` routes external inputs to `tv-viewer-sub1..4`, `recon-g1` CMD 2-3); reachable only when fullscreen Live TV/TVPlus enters stacked VS1 |
| S4 | `LaunchTVViewerAppWithRatioInfo(appID, source, state, pos)` (`:543-581`) | Ratio via S1 against `LaunchState`. This is the **reuse path**: `MVPreviewRequestControl.cs:678` re-sends a fresh ratio when Multi View reuses an existing viewer/source/pane — the path the RUNBOOK already flagged for the stacked symptom. Runs inside `FSParallelThread.Task` |
| S5 | `LaunchTVViewerAppWithSource` (`:473-502`), caller `MVPreviewRequestControl.cs:926` (`MVLaunchBy.SourcesPreview`, viewer already on top) | No ratio parameter — but the ScreenOnScreen method it lands in (`MVLauncher._LaunchTVViewerAppWithSource`, `:725-782`) **does** send `ratio` at `:764`, computed by ScreenOnScreen's own helper → unconditionally `16_9` in the stacked layout. **Not** covered by S1+S2 (F6) |
| S6 | `LaunchTVViewerSubAppWithSource` (`:342-371`), called from `MVMultiHDMIController.ProcessToSetSourceAgain` (`:260-272`) | Sends **no `ratio` key** (only `multiview_mode`, `called_app`). Trigger is **PBP mode change** (`OnChangedPBPMode`, `:199-208` — cold PBP entry / adding 2nd HDMI), **not** PC sleep/wake (which hits `On*NoSignal`/`OnTvsSignalChange`, `:387-420`). Loops `Screen1..ScreenCount` → affects **both** panes. Whether a sub-viewer retains its previous ratio is [UNVERIFIED] |
| X | `CompSource` (`s/source.layer.hdmi` `OnSelected`), invoked from MSView at `ContextualMenuContentListView.cs:457` and `AddScreenButtonControl.cs:842` | **Audited in Phase 0 (`decompiled/CompSource`).** `CompSource.dll` is loaded in-process in MultiScreen; its selection handler can directly call `ScreenOnScreen` `MVLauncher.LaunchTVViewerAppWithSourceInfo(..., "")` in one branch. Contextual-menu / Add View source selection is therefore a possible MSView-independent re-entry path and must be tested in C3b (final `sub1`/`sub2` behavior unproven until live test) |
| — | `MVLauncher` in **ScreenOnScreen** (do not patch): `_LaunchTVViewerAppWithSourceInfo` + private `GetScreenRatioValue(pos)` (`:985-998`) | If MSView passed an empty ratio, falls back to its own helper: `32_9` iff Screen1 and `CheckIfUltraWideLayout()` (state name contains `ULTRAWIDE`, with FullScreen→NextState handling). Stacked state name is `L_Screen2_DEFAULT_LL` → `16_9` |

Also audited, out of scope: `PresetSelectChannelDataManager.TuneLiveTV`
(`:207-223`) launches `org.tizen.tv-viewer` with no `ratio` key (tuner channel
selection; unreachable for DP/HDMI2). No non-MSView decompiled assembly
launches the stacked PC viewers (`CompMultiScreen`, `MultiViewSetupApp` only
call `MVLauncher.LaunchMultiView*`).

Consequence: in the stacked layout every path above converges on `16_9` (or
no ratio) for both panes. The fix must (a) change S1's answer under an
explicit stacked discriminator, (b) make S2 always supply a non-empty,
correctly-stated ratio so the ScreenOnScreen fallback never fires, and
(c) reroute S5 under the discriminator, since S5's ratio is computed inside
ScreenOnScreen and cannot be influenced via S1.

## 3. Discriminator (exact, null-safe; why stock stays stock)

Stock side-by-side uses the same LayoutID, so the name alone cannot
discriminate. Final predicate (Neon delta #2, types verified against
`MVLayoutStyleJson.cs:30-32`, `MVScreenInfoJson.cs:9`,
`MVScreenInfoSizeJson.cs:8-11`, `ScreenInfo.cs:3-10`). Pure function of
`state.GetLayoutData()`: read-only, thread-safe from S4's worker thread,
never throws, and must NOT call `MVLayoutDataManager.GetMVLayoutStyle`
(mutates `curIndex`):

```csharp
private static bool IsStacked(MVState state)
{
    if (state == null || state.Name != "L_Screen2_DEFAULT_LL")
        return false;
    MVLayoutStyleJson data = state.GetLayoutData();
    if (data == null || data.Layout == null || data.ScreenInfo == null)
        return false;
    if (data.Layout.LayoutTypes != LayoutTypes.FlexV)
        return false;
    if (!data.ScreenInfo.TryGetValue(ScreenInfo.ScreenInfo1, out MVScreenInfoJson s1) || s1?.size == null)
        return false;
    if (!data.ScreenInfo.TryGetValue(ScreenInfo.ScreenInfo2, out MVScreenInfoJson s2) || s2?.size == null)
        return false;
    return s1.size.Width == 240f && s1.size.Height == 68f
        && s2.size.Width == 240f && s2.size.Height == 67f;
}
```

Verified disjoint from all 48 stock layout JSONs and the hardcoded
`MVLayoutDefault*` fallbacks (FlexH 120-wide). `MVLayoutStyleJson` is
immutable post-deserialization; resize actions switch `LayoutID` rather
than mutating `ScreenInfo` sizes, so exact float equality is stable.
False on stock JSON even if the patched DLL is still mounted
(revert-order independent, proven live in Phase 3b); false in genuine
UltraWide. If G3 geometry ever changes, this predicate changes in the
same reviewed artifact cycle.

## 4. Patch specification (minimal IL, `MSView.dll` only)

State resolution shared by S2/S5 (fixes F1; `StateMachineControl` at
`MSView.Controls.StateChange/StateMachineControl.cs:394,400`):

```csharp
// non-relaunch: the state being entered, else current
MVState ActiveState() =>
    Singleton<StateMachineControl>.GetInstance().GetNextMVState()
    ?? Singleton<StateMachineControl>.GetInstance().GetCurMVState();
// relaunch: the state being entered, else the original LaunchState
```

1. **S1** `GetScreenRatioValue`: at entry,
   `if (IsStacked(state)) return "32_9";` regardless of position; add a
   null-guard so a null `state` falls through to the existing `16_9`
   default instead of throwing at `state.IsUltraWideMode()`. Covers
   S2-relaunch and S4-reuse. Note S4 passes `LaunchState` — sound here
   because S4 only fires on reuse within the already-launched state, and
   `IsStacked` is pure on that state's layout data.
2. **S2** `LaunchTVViewerAppWithSourceInfo`: replace `:434-438` with
   synchronous caller-thread resolution (evaluated **before** the
   `isAsync` closure captures `ratio`, `:441-460` unchanged):

   ```csharp
   MVState targetState = isRelaunchCase
       ? (Singleton<StateMachineControl>.GetInstance().GetNextMVState()
          ?? Singleton<VirtualScreenContext>.GetInstance().LaunchState)
       : (Singleton<StateMachineControl>.GetInstance().GetNextMVState()
          ?? Singleton<StateMachineControl>.GetInstance().GetCurMVState());
   string ratio = GetScreenRatioValue(targetState, pos);
   ```

   Cold launch now passes a non-empty ratio (ScreenOnScreen fallback
   unreachable from MSView). Handles Init (FullScreen→NextState; avoids
   the stale pre-load default snapshot on `LaunchState`),
   AddScreen/RemoveScreen (NextState), LiveTVPreview (CurState),
   Relaunch (NextState after `CheckVerticalScreenOnRelaunch`), and the
   pre-RequestRelaunch reuse check (`NextState == null` → `LaunchState`)
   with no false positives, no false negatives, and — since S1's stock
   UltraWide branch is preserved and now actually consulted on cold
   launch with the *entered* state — no stock regression (the
   UltraWide→Normal stale-`32_9` case in F1 was an artifact of reading
   `LaunchState`, which this avoids). `GetScreenRatioValue` must
   tolerate a null `targetState` (item 1's guard).
3. **S5** `LaunchTVViewerAppWithSource`: **patch in v1** (F6). Under
   `IsStacked(ActiveState())`, build
   `new MVLaunchSourceInfo { change_source = source }` and call
   `MVLauncher.LaunchTVViewerAppWithSourceInfo(pos, info, "32_9", string.Empty, false)`,
   preserving the existing sync/async branch structure; otherwise the
   original `MVLauncher.LaunchTVViewerAppWithSource(pos, source)` call
   is untouched. Implementation note: delegating to the patched S2
   instead is a candidate IL simplification (it recomputes the same
   ratio and handles async), admissible only if Phase 1 code comparison
   shows `_LaunchTVViewerAppWithSourceInfo` with a `change_source`-only
   info is extras-equivalent to `_LaunchTVViewerAppWithSource` **apart
   from** the ratio value (caller-id / loading-banner / service-id
   handling must be diffed) and the effective async flag preserves
   S5's `isAsync && pos != Screen1` threading. The choice and its diff
   go into the C3 panel packet either way.
4. **S3** bool overload: **leave untouched in v1** (proven unreachable
   for dual-PC DP/HDMI2, §2). If Live-TV+PC stacked entry is ever
   wanted: `if (!isUltraWideRatio && IsStacked(…LaunchState)) isUltraWideRatio = true;`
   as a separate reviewed change.
5. **S6**: **leave untouched in v1, held as v2** behind Phase 3
   evidence. If the 1-PC→add-2nd-PC PBP transition resets either pane,
   v2 adds `ExtraData.Add("ratio", "32_9")` gated on
   `IsStacked(GetCurMVState())` — separate panel item (changes request
   shape, not just a value).
6. Explicitly **not** a binary string swap (`"16_9"`/`"32_9"` are
   equal-length in the `#US` heap): undiscriminated, corrupts the
   `ScreenRatioValueMap` contract. Rejected.

## 5. Phases (existing gate machinery throughout)

All live steps go through `impl/run_gate.sh` + `impl/check_report.py` with
pinned hashes in `impl/ARTIFACT_SHA256SUMS`, fresh session names,
`WIN_SH_NO_RETRY=1`, timeout = UNKNOWN STATE, owner closes Multi View
before every `s-stop`, cold power-cycle as ultimate fallback — identical
to G2/G3. Staging order is the proven G2/G3 order (**stage while the app
is still running → `s-stop` → `s-start` → `s-harvest`**); staging after
`s-stop` breaks the stage scripts' `APP_OBSERVATION_OK` line (F4). Push
only on unanimous panel **APPROVE TO PUSH** (Neon xhigh ×2, Astra max ×2)
at each checkpoint.

### Phase 0 — Causal evidence + pre-Phase-1 recon (read-only) [satisfies 3B]

One new read-only session (`impl/s-recon-ratio.txt`, modeled on
`s-harvest.txt`; run while the stacked layout is open with both PCs live):

- Device state first: JSON + DLL dev:ino/digest/mount lines in PID 1 and
  app views (is `g3a-1` stacked JSON still staged? `g3-harv-1` says it
  was: `fdbb9575…`, `18:1608541`).
- **Ratio actually received:** for each live `tv-viewer-sub*` PID, capture
  `/proc/<pid>/cmdline` (AUL launch bundle; `recon-g1` CMD 9 showed
  viewer PIDs carry serialized extras) and extract the `ratio` value on
  device; probe `dlogutil -b public -d` and `dlogutil -b vlog -d`
  opportunistically (main buffer proven empty — do not gate on it).
- **DLL prestate:** `stat -c %d:%i:%u:%g:%a:%s`, `chsmack`, `sha256sum`
  on `/usr/apps/com.samsung.tv.coba.msview/shared/res/MSView.dll`
  (expecting `0:0:644:3874816`, SMACK `_`, sha256 `006beb1e…` per
  `sessions/pull-03.out/msview.tar.gz` `--numeric-owner` `0/0`,
  `recon-07` CMD 6 `ls -laZ`, and `recon-01.log` `uid=0(owner)` —
  Phase 0 records the measured `dev:ino` for the panel packet).
- **Marker sink:** SMACK label + write permission of `/run/user/5001/`
  for `User::Pkg::com.samsung.tv.multiscreen` (already the app's own
  `fileLogPath` tmpfs dir, `MultiScreen.cs:187`).
- **Blast radius / CompSource:** `/proc/$P/maps` for the multiscreen app
  (every loaded DLL), search `/usr/apps` + `/opt/usr/apps` for other
  `coba.msview` / `MSView.dll` references, locate `CompSource` bits for
  pull+decompile: does `s/source.layer.hdmi` `OnSelected` call
  `MVLauncher.LaunchTVViewer*` directly or re-enter via AppControl?
- **Exit criterion:** filled table {cold (from AUL bundles), and any
  observable reuse/reconnect indication} × {sub1, sub2} → ratio sent.
  Expected `16_9`. If any pane already receives `32_9`: stop — this
  plan is void.

### Phase 0b — Optional cheap falsifier [panel-reviewed; before Phase 1 spend]

While the G3 stack is live, send **one** supervised AppControl to
`org.tizen.tv-viewer-sub1` replicating S4's exact extras
(`multiview_mode=<current source>`, `ratio=32_9`, no-raise-window),
bundle format copied from the Phase 0 AUL evidence. If the top pane does
not un-pillarbox, the native viewer ignores `ratio` for PBP external
sources and this entire DLL programme is void — learned for the price of
one launch request instead of a patch cycle (F10). This is a live-device
action: gate it like one (own session artifact, exact command reviewed,
owner watching the pane).

### Phase 1 — Host-side build (no device contact)

- Pin the input: `impl/g4/orig/MSView.dll`, sha256 `006beb1e…6220`
  (3,874,816 B, byte-identical to the pulled device copy). Binary facts
  (Neon F3, driver-corroborated): Machine `0x7abd` (Linux ARM32 R2R
  composite), `CORFLAGS=0x4` (`IL_LIBRARY` only), **no** strong-name
  signature / public key, no `.ni.dll`, R2R v5.4 with 5,300/5,984
  MethodDefs native-compiled **including all patch targets and their
  async lambdas**. Positive signals: a pure-IL assembly already runs in
  this app's orbit (`VirtualRemoteControlNUIGadget.dll`: `0x014c`,
  ILONLY, no `.ni.dll`), and `author-signature.xml`'s hash for
  `MSView.dll` already mismatches the on-disk file (Crossgen2 ran
  in-place after signing) yet the file loads.
- **R2R handling: full-module strip.** dnlib resave writes a pure-IL
  assembly (`Machine=0x014c`, `CORFLAGS` ILONLY,
  `ManagedNativeHeader=(0,0)`), eliminating all intra-assembly R2R
  shadowing at once; there is no per-method invalidation to attempt.
  The residual question — does Tizen's loader/JIT accept and execute it
  under `uep`/`sfd` — is exactly what Phase 2 probes, with volatile
  recovery.
- Finish the §4.3 S5 choice by diffing the two ScreenOnScreen send
  paths. Confirm the Phase 0 `CompSource` verdict before locking patch
  scope; if `CompSource` bypasses MSView, contextual-menu source
  changes are documented as a known `16_9` re-entry (or scope expands
  only by a new owner/panel decision — PLAN forbids ScreenOnScreen
  edits, and patching a second assembly is a new gate).
- Tooling (new; host has `dotnet` 8 SDK + `ilspycmd` 8.2, needs
  `DOTNET_ROLL_FORWARD=LatestMajor`; NuGet reachable):
  - `impl/g4/patch/` — dnlib IL editor (`MetadataFlags.PreserveAll`
    where feasible; structure modeled on `impl/deser/`). Modes:
    `noop`, `ratio`, `dump` (per-method normalized IL/EH/local-sig
    hashes for validation). IL edits only; **no** recompile from
    decompiled C#.
  - `impl/g4/build_patch.py` (modeled on `impl/build_layout.py`):
    asserts input hash, produces `impl/g4/out/MSView.noop.dll` and
    `impl/g4/out/MSView.ratio32.dll`, prints hashes. Byte-stable output
    for a stable SHA-256 (verify by double build).
  - `impl/g4/validate_patch.py` (modeled on `impl/validate_layout.py`):
    PE/CLR asserts (`Machine`, ILONLY, `ManagedNativeHeader` zero);
    method-set equality vs original; normalized-IL equality for every
    non-whitelisted method; `ilspycmd` decompile-diff limited to §4
    methods + marker; whitelist per build (noop: S1, S2 + added marker
    helper; ratio: S1, S2, S5 + added helpers).
  - `impl/g4/test_patch.py` (modeled on `impl/test_validate.py`):
    wrong-input-hash refusal, tampered-DLL rejection, discriminator IL
    shape (FlexV test, `TryGetValue` ×2, `240f/68f/67f` literals),
    marker present in noop only.

### Phase 2 — No-op round-trip load test [Checkpoint C3a; first live DLL push]

Proves PLAN's G4 precondition: a bind-mounted rebuilt `MSView.dll`
loads **and executes** despite R2R stripping and `uep`/`sfd`, and
supplies the reuse-path causal evidence Phase 0's AUL bundles cannot
(bundles show cold launch only). `MSView.noop.dll` is behaviour-neutral
except markers: a helper appends one line per call to the Phase-0-
verified volatile sink (expected `/run/user/5001/ark-g4-marker.log`,
inside `try/catch`, never throwing into the launch path), invoked from
**both** S2 (logging `pos`, `isAsync`, `isRelaunchCase`, the ratio
variable actually passed — `""` on cold launch in the noop build) and
S1 (logging `state.Name`, `pos`, returned ratio). Marker-as-logger is
acceptable at C3a **only** after Phase 0's cmdline evidence, with the
noop diff limited to logging and R2R-strip flags host-verified (F2).
`FSLogger`/`dlogutil` are not used: dead channel.

- Prerequisite: if Phase 0 shows the G3 stacked JSON still staged,
  revert it first (`s-stop → s-unmount → s-start → s-harvest`) so
  Phase 2 runs against clean stock (F9).
- New/changed artifacts, modeled line-for-line on the proven v5/v7
  scripts: `impl/s-stage-msview-{noop,ratio}.txt` (prestate-first: zero
  mounts on the DLL path, pinned stock digest + exact metadata + SMACK
  label asserted, then `STOCK_DEVINO` captured and echoed dynamically
  since stock `dev:ino` is absent from prior session reports; fresh
  `mktemp -d /tmp/ark-mv-dll.XXXXXXXX` — distinct prefix, F8; one-shot
  HTTP fetch from PC1 serving `impl/g4/out`; staged digest pinned;
  exact metadata `0:0 644` + full-string SMACK label `_`;
  single bind in PID 1 ns; post-bind exactly-one-mount + digest +
  dev:ino, staged inode ≠ stock; `STAGED_DEVINO` echo) and
  `impl/s-unmount-msview.txt` (strict source-object identity `SID==TID`,
  whitelist accepting **both** noop and ratio32 digests).
  `impl/run_gate.sh` gains marker bindings for both files and for
  `s-recon-ratio.txt`; `impl/test_shell_gates_msview.py` adds stub
  scenarios (DLL target/metadata, dual-mount non-interference with the
  JSON scripts); `s-harvest.txt` gains a DLL block (dev:ino + sha256 +
  mountinfo line for the DLL path in app + PID 1 views, plus boat-tail
  read of the marker file when present) as a new pinned version.
- Sequence (F4 order): owner closes MV → `s-stage-msview-noop` (app still
  running, old inode mapped) → `s-stop` → `s-start` → `s-harvest`
  (sufficiency rule applied to the DLL identities) → owner opens
  **stock** Multi View cold (hits S2) → source change / close-reopen
  (hits S4→S1) → read-only harvest reads the marker file.
- **Pass:** app starts within the existing timeouts (JIT of a pure-IL
  3.9 MB assembly must fit `s-start`'s budget — watch it), MV works,
  marker lines present for both paths with ratio values matching the
  code-derived expectation (`""` cold, `16_9` reuse). Revert fully
  (`s-stop → s-unmount-msview → s-start → s-harvest`) and verify stock
  before Phase 3 is scheduled.
- Failure modes are the probe: `uep`/`sfd` rejection, JIT/loader
  refusal, SMACK denial, supervisor crash-loop (`Restart=always` 5 s,
  StartLimit 5/10 s → unit gives up, MV unavailable until unmount).
  Recovery: hot unmount or cold power-cycle (volatile tmpfs);
  single-view monitor function does not depend on this app (Phase 0
  consumer check).

### Phase 3 — Ratio patch live trial [Checkpoint C3b]

Only if Phase 0 proved `16_9` is sent, (Phase 0b if run did not falsify
consumption), and Phase 2 passed.

- Sequence: owner closes MV → `s-stage-stacked` → `s-stage-msview-ratio`
  (both staged while app running) → `s-stop` →
  `s-start` → `s-harvest` (both identities) → owner opens MV, both PCs
  at current timings.
- Measure (PLAN §7 subset): both panes fill columns 0–3839 with
  `patterns/pattern_3840x1080.png` (bar width before/after); Phase 0
  cmdline capture repeated now expects `ratio=32_9` in both AUL
  bundles; re-assert fill + ratio after each of: MV close/reopen (S4
  reuse), SourcesPreview re-entry (S5), top↔bottom source swap,
  **1-PC → add-2nd-PC (PBP transition, S6)**, PC sleep/wake, standby
  wake. Contextual-menu / Add View source selection is explicitly exercised
  after patched ratio is active to test the `CompSource` direct-`MVLauncher`
  branch (final `sub1`/`sub2` behavior unproven until live test).
- **Phase 3b — discriminator regression (adopted, Neon §9#3 = YES):**
  with ratio32 still mounted, unmount only the JSON
  (`s-stop → s-unmount → s-start`), owner verifies stock side-by-side
  PBP and stock single-input UltraWide 32:9 both behave as shipped.
  Proves revert-order independence directly.
- Branches:
  - **Fill + `32_9` in both bundles → success.** Next, separately: the
    3A′ pixel-height decision (3840×1088 + 3840×1072) with owner
    sign-off.
  - **`32_9` sent, bars unchanged → hypothesis falsified** (viewer
    ignores ratio for PBP sources). Revert, Fallback 1.
  - **Fill lost only on PBP transition → S6 implicated** (both panes,
    not just bottom — F7). Panel decision on the §4.5 v2 artifact.
  - **Fill lost after contextual-menu source pick → `CompSource`
    bypass confirmed.** Document; scope decision per Phase 1 note.
  - **Crash / load refusal → revert**, Fallback 1/2.

### Phase 4 — Revert and stock regression

Owner closes MV → `s-stop` → `s-unmount-msview` → (JSON already
unmounted in 3b, else `s-unmount`) → `s-start` → `s-harvest`: stock
identities on both paths (JSON `45849:73739` / `d4a4deda…`; DLL values
from Phase 0), no mount lines in either view, marker file gone (tmpfs
`/run`). RUNBOOK checkpoint-log entry records every session name and
verdict.

## 6. Deliverables

`impl/g4/RATIO-PLAN.md` (this file) · `impl/g4/patch/` ·
`impl/g4/build_patch.py` · `impl/g4/validate_patch.py` ·
`impl/g4/test_patch.py` · `impl/g4/out/MSView.noop.dll` ·
`impl/g4/out/MSView.ratio32.dll` · `impl/s-recon-ratio.txt` ·
`impl/s-stage-msview-{noop,ratio}.txt` · `impl/s-unmount-msview.txt` ·
`impl/run_gate.sh` marker bindings · `impl/test_shell_gates_msview.py` ·
`impl/s-harvest.txt` DLL block (new pinned version) ·
`impl/ARTIFACT_SHA256SUMS` additions · `impl/RUNBOOK.md` gate rows +
checkpoint entries · `sessions/g4*` / `sessions/recon-ratio*` evidence ·
pulled `CompSource` under `sessions/` when Phase 0 runs.

## 7. Risks (with the phase that settles each)

| Risk | Settled |
|---|---|
| Loader/JIT rejects R2R-stripped pure-IL DLL (`uep`/`sfd`/IMA), or JIT busts `s-start` timeout | Phase 2 probe; volatile recovery |
| tv-viewer ignores `ratio=32_9` for PBP external sources | Phase 0b cheaply, else Phase 3 |
| `CompSource` launches viewers bypassing MSView | Phase 0 audit; Phase 3 menu-pick test |
| S6 (no ratio key) resets BOTH panes on PBP transition | Phase 3 1→2-PC test; v2 item §4.5 |
| Wrong SMACK/owner/mode on staged DLL → load denied | Phase 0 measures, stage pins; Phase 2 surfaces |
| App crash-loop makes MV unavailable mid-test | Supervisor StartLimit bounds it; unmount/power-cycle |
| Discriminator false-positive on stock | §3 geometry conjuncts + Phase 3b live regression |
| AUL cmdline truncated/reshaped → ratio not extractable on device | Phase 0 (pull bundle files if needed; marker in Phase 2 is fallback for reuse only) |
| Firmware update changes `MSView.dll` | Prestate hash/identity checks refuse — by design |

## 8. Alternatives considered and rejected

- **Data-only / vconf / featureconf route:** none exists (Neon F10,
  code-audited): both ratio helpers hardcode `Screen1` for `32_9`
  (`AppLauncher.cs:612`, `MVLauncher.cs:988`), and an `ULTRAWIDE`
  LayoutID/`LayoutMode=UltraWide` (`MVLayoutStyleJson.cs:122-125`)
  breaks the PBP entry (`ContentMultiHDMIListControl.cs:50` requires
  `IsNotUltraWideMode()`).
- **Patch ScreenOnScreen's helper instead:** forbidden by PLAN G4 and
  unnecessary once S2/S5 always supply the ratio from MSView.
- **Hex-swap `"16_9"`/`"32_9"` strings:** §4.6.
- **Modify and flash the firmware zip:** AES-encrypted sections, no
  signing path (`notes/01`). The volatile bind-mount via
  `scripts/arkroot.py` + `impl/run_gate.sh` is the project's
  established modification mechanism and is sufficient here.

## 9. Review disposition and remaining decisions

Neon (max) review of v1: **BLOCK**, F1–F6 blocking, F7–F10
non-blocking; all adopted above (F1 §4.2 state resolution; F2 §5
Phase 0/2 channel replacement; F3 §5 Phase 1 full-strip + validation;
F4 stage-before-stop order; F5 §3 exact predicate; F6 §4.3 S5 patch +
`CompSource` Phase 0 closure; F7 S6 trigger/scope corrections; F8 §6
gate-machinery deliverables, `ark-mv-dll` prefix, dual-digest whitelist,
real DLL metadata; F9 conditional G3-JSON revert + citation fix
`AppLauncher.cs:529,568,571`; F10 Phase 0b). Neon decision #3:
**YES** — Phase 3b discriminator regression adopted.

Execution disposition (2026-11-25) — **CLOSED-FALSIFIED**:
1. Full panel waived by owner; Neon implementation review approved host
   artifacts with F1/F3 fixes; Phase 0 (`recon-ratio-2`) and Phase 2 / C3a
   (14 sessions, all `GATE: MET`) passed and reverted cleanly to stock.
2. Phase 0b was skipped; **Phase 3 / C3b ran on 2026-11-25 (11 sessions,
   11/11 `GATE: MET`, zero errors/timeouts) and closed this route as
   FALSIFIED:** `recon-ratio-3` proved `ratio=32_9` was delivered in live AUL
   bundles (`...ADMyXzkA`) to both `sub1` (PID `26257`, DisplayPort) and `sub2`
   (PID `16472`, HDMI2) from MultiScreen PID `23890` with patched
   `MSView.ratio32.dll` (inode `2090893`) mapped, while owner visual/signal
   control confirmed fullscreen `patterns/pattern_3840x1080.png` remained
   centered/squeezed into a 16:9 box with PC1 Windows reporting Desktop
   `3840x1080`, Active signal `3840x1080`, `120 Hz`. The stacked JSON geometry
   itself remains proven from G3; the blocker is native PBP sub-viewer
   presentation of external inputs.
3. §4.3 S5 implementation (**DECIDED:** delegation to patched S2 with
   `effAsync = isAsync && pos != Screen1`; extras-equivalence verified
   by code diff of the two `ScreenOnScreen` send paths; F5 known delta
   accepted per Neon impl review 2026-11-25).
4. Extended exercises (close/reopen fill matrix, sidebar Recent S1/S4 reuse,
   `CompSource` menu probe, 1→2-PC PBP S6 probe, standby/DPMS-wake survival)
   and Phase 3b discriminator regression were **skipped** under the falsified
   branch (`CompSource`/S6 moot for this approach). Phase 4 full revert passed
   (final stock PID `31085` ticks `20523110` MainPID `31611`, zero mounts).
5. G6 unattended cold-boot persistence remains out of scope per owner decision.
   **No further G4 aspect work is planned**; next viable direction is **PLAN
   Fallback 1** (PC1 hosts PC2 pane at native `3840x2160` via Sunshine/Apollo +
   Moonlight or capture) as a separate future owner decision (not started).
6. **Post-closure read-only scaler diagnostic addendum (2026-11-25; does NOT
   reopen the CLOSED-FALSIFIED `MSView.dll` ratio route):** stock A/B read-only
   captures `diag-uw-1` (single-input 32:9 UltraWide, `GATE: MET`) vs
   `diag-pbp-1` (side-by-side 2-PC PBP, `GATE: MET`, pure stock / zero mounts)
   showed `memory/avoc/real_gamemode` `1→0`, `memory/detection/game` `0→-1`,
   `memory/visualcontroller/running_state` `done→conflict`, `multiscreen`
   `off→on`, picture DB keys unchanged (`picture_size=0`,
   `picture_size_widetv=4`), and silent dlog/journal channels (no enum/`dstRect`/
   `winSize` exposed by v1 `s-diag-scaler.txt`, so B2-with-v1 is not useful).
   Follow-up binary trace (`NeonAltLevels32x9`, see `impl/RUNBOOK.md` row 12
   and checkpoint log) found `IsRealGameModeEnabled` calls
   `libavoc.so::avoc_get_real_game_mode` (unpulled/unproven backing),
   `libtvs-ext.so` watches `memory/avoc/real_gamemode` but re-queries avoc,
   `SetPictureSize` gates `ScreenState` 1/2 and loses cache on callbacks, and
   `/usr/bin/enlightenment_info` is present (uninvoked in v1). Any follow-on
   scaler probe (analyst-recommended Exp (iii) stacked `enlightenment_info` v2
   + `/usr/lib/libavoc.so` pull, then (i) vconf flip → (ii) managed
   `SetPictureSize` probe → (iv) ELF canary) is **pending owner decision (NOT
   approved, NOT run)**; **PLAN Fallback 1** remains unchanged.

7. **Post-diagnostic stacked `real_gamemode` flip test addendum (2026-11-25; executed under owner go-ahead after plan closure; `MSView.dll` route remains CLOSED-FALSIFIED):** Following `pull-libavoc-1` (CONFIG-BACKED), the 14-session stacked flip + window-geometry chain (`exp3-stage-json-1`..`exp3-rev-harv-1`, 14/14 `GATE: MET`, zero errors/timeouts, fully reverted to stock PID `10896` ticks `24701274`, zero mounts) **FALSIFIED** the `vconf` `memory/avoc/real_gamemode` flip route in both orders: after-open (`flip-gm-1` → `diag-win-2`/`diag-win-3`) held key `1` with no visual change, no resize of existing streams (`KEY_HELD_GEOMETRY_UNCHANGED`), and no stream reprepare on resize/swap (`KEY_HELD_NO_REPREPARE`); before-open (`flip-gm-2` with MV closed → `diag-win-4` after reopen) was overwritten back to `0` by `avocd` on MV entry (`KEY_REWRITTEN_AT_OPEN`, fresh subs `17337`/`5949`, rects unchanged; no unflip gate was run because `diag-win-4` proved key was already `0`). `diag-win-1..4` also confirmed **clamp ownership at the `tvs-daemon` video surface level**: `tv-viewer-sub1`/`sub2` app/compositor windows are already full-width (`3840x1088@0,0` and `3840x1072@0,1088`) while `tvs-daemon` (PID `240`) `tvvideosink-area`/`VS::Subsurface` surfaces are centered 16:9 (`1934x1088@953,0` and `1906x1072@967,1088`). The `MSView.dll` ratio route remains **CLOSED-FALSIFIED**. Remaining scaler-level candidates — managed pure-IL `GetPictureSize`/`SetPictureSize` probe via stock `TVService.dll` (expected to hit `ScreenState` PIG gate per disasm; clean rejection is itself decisive), then native ELF canary only if justified — alongside guaranteed **PLAN Fallback 1** remain a separate future owner decision (**NOT approved, NOT run**).

8. **Post-diagnostic E1 read-only timing & signal sensor addendum (2026-11-26; executed on stock side-by-side layout `L_Screen2_DEFAULT_LL` with zero mounts; `MSView.dll` route remains CLOSED-FALSIFIED):** Five read-only sessions (`timing-poll-dual-1`, `timing-listen-1`, `timing-poll-pc1-1080p60-1`, `timing-poll-pc1-1080p60-2`, `timing-poll-pc1-back-1`; 5/5 `GATE: MET`, zero errors) **PROVED** the `IAVControl.GetResolution` poll sensor across a full A/B/A wire-timing cycle: `Main(1) sub=1` (`DisplayPort`) tracked `3840x1080@12019` → `1920x1080@12000` (`WIRE_CHANGED`, after resolving the `timing-poll-pc1-1080p60-1` NVIDIA GPU-scaling confound by switching NVIDIA scaling to Display) → `3840x1080@12019` (`TRACKS_BOTH_WAYS`), while `Main(1) sub=2` (`HDMI2`) remained `1920x1080@5973` throughout. Because `res=327782`, `hTotal=4000`, `vTotal=1144`, and `hFreq=137280` echo `sub1` on both subs (and stayed stale across the switch), consumers **must** read `horiz`/`vert`/`freq` only (~1 Hz poll with debounce). Event callbacks (`timing-listen-1`: 32/32 subs, 0 callbacks in 90,047 ms) remain **UNPROVEN** (not disproven) due to ~40 s dispatch-lag timing ambiguity. Two operating rules are recorded from owner correction (2026-11-26): (a) all future geometry/intervention tests **must** run **while stacked** (not side-by-side), because side-by-side panes are 1920-wide and cannot exhibit the squeeze/fill difference (side-by-side remains valid for read-only timing attribution only); (b) live choreography uses a single owner action per orchestrator message with explicit hold points (no timed multi-step sequences). Next candidates — `enlightenment -transform` A/B on the VD window under stacked (or `enlightenment`/`libvirtualscreen-linker` pull) alongside **PLAN Fallback 1** — remain **pending owner decision (NOT approved, NOT run)**.

9. **Post-diagnostic stacked compositor `-transform` A/B synthesis addendum (2026-11-26; PARTIAL / PAUSED; `MSView.dll` route remains CLOSED-FALSIFIED):** Twelve sessions under stacked `MVLayout2Screen.stacked.json` (`tform-stage-json-1`..`tform-harv-1`, `diag-win3-base-1`, `probe2-get-stacked-1`, `transform-on-1`, `diag-win3-post-1`, `transform-parent-1`, `transform-on-2`, `transform-off-1`, `diag-win3-post2`; 12/12 `rc=0`, `errors=[]`, MultiScreen PID `16772` ticks `44947012`, stock `MSView.dll` `45849:81766`) mapped all four `(Parent tvvideosink-area slot 1, VD VS::Subsurface slot 1)` states on `sub1` (`-946 0 198 100 0 0`; `sub2` untouched): `(OFF,OFF)` baseline `1934x1088@953,0` (`rest=0x48`, squeezed/bars) → `(OFF,ON)` VD `3830x1088@0,0` while parent stayed `1934x1088@953,0` (`rest=0x48`, aspect unsquished but side black bars remained) → `(ON,ON)` parent `3830x1088@0,0` while VD snapped back to `1934x1088@953,0` with HWC `restriction=0x68` (repeating VD ON in `transform-on-2` was a no-op; squeezed/bars) → `(ON,OFF)` disabling VD slot 1 cleared `0x68→0x48` and caused VD to **inherit** parent's `3830x1088@0,0` (`HWC dst 3830x1088+0+0`), removing the wide black bars (Start button visible) with a slight bilateral left/right edge cutoff (exact crop % and origin — upstream `tvs-daemon` overscan vs `CL` overlay bezel vs internal transform scale/origin — unresolved without `patterns/pattern_3840x1080.png`). Owner closed Multi View for gaming before calibration/revert completed: `diag-win3-post2` (`17:06:06`) confirmed `sub1`/`sub2` volatile surfaces are destroyed (`ScreenCount=0`), **but stacked JSON `18:4378520` (`fdbb9575…`) remains bind-mounted in tmpfs** on PID 1 and PID `16772` unless the monitor reboots; **final revert has not been performed and no permanent stock state is claimed**. Next resume (one owner action per step, see `impl/RUNBOOK.md` row 20 & checkpoint log) uses already-pinned artifacts (`s-harvest` → baseline `s-diag-window3` with `patterns/pattern_3840x1080.png` → direct parent-only `s-transform-parent-on` `(OFF,OFF)→(ON,OFF)` → `s-diag-window3` → `s-transform-parent-off` → JSON revert); any new transform parameters (e.g. diagnostic shrink `x=-864, scale_x=190%` or centered `x=-941, scale_x=198%`) require a **separate host prep slice** before running.

10. **Post-diagnostic stacked compositor `-transform` completion addendum (2026-11-27; WORKING RUNTIME WORKAROUND PROVEN & LEFT LIVE; `MSView.dll` route remains CLOSED-FALSIFIED):** Across 30 total sessions in rows 19–22 (`29/30` `GATE: MET`, `1 NOT MET` = `transform-root-off-1` guard abort), follow-on cycles (`tform-resume-harv-1`..`diag-win3-post5`) resolved order dependence (parent-alone from clean `transform-parent-2` = `NO_EFFECT`; VD-alone = parent-clipped; parent-on atop VD = `NO_EFFECT`/conflict; root-on atop VD = compounding) and proved the **minimal root-only per-sub recipe** on fresh stacked surfaces (VD slot 1 and parent slot 1 OFF): `sub1` (`tv-viewer-sub1` root) `-1887 0 198 100 0 0` (`transform-root-on2-1`) → `3829x1088@0,0`, and `sub2` (`tv-viewer-sub2` root) `-1944 0 201 100 0 0` (`transform-sub2root-on-1`) → `3831x1072@0,1088` (`diag-win3-post5`: `BOTH_FILLED_PERSISTING`, full `1920x1080` logical VD `src` on both panes; owner confirmed both panes full-width, correct aspect, whole desktop visible). **Architectural verdict:** compositor `-transform` is a **working runtime workaround, not a native `tvs-daemon` scaler fix** (the `MSView.dll` ratio route remains CLOSED-FALSIFIED). Transforms are **per-surface volatile** (closing MV, viewer relaunch, or reboot destroys them; closing MV does not unmount the tmpfs stacked JSON `18:4378520`), so **per-launch reapply** is required (currently left live per owner decision 2026-11-27; stock restore = close MV + `tform-rev-*-2` JSON revert or cold power-cycle). Known side effects/unknowns: app root `CL` graphics planes scale ~2× (`7603x1088@-1887,0` / `7718x1072@-1944,1088`, OSD/banner stretch uncharacterized), persistence across source changes/sleep is untested, and the 11 px/9 px shortfall vs 3840 is negligible (`sx=199`/`202` not recommended due to overflow/crop risk). **Microagent automation candidate:** automatically apply the two root transforms on stacked MV open via root session (paired with E1 `IAVControl.GetResolution` poll sensor and `patterns/pattern_3840x1080_cropcal.png` verification), alongside **PLAN Fallback 1** as the zero-monitor-risk alternative.
