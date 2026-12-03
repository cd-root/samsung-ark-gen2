# TvsTimingProbe (E1 Read-Only Timing & Signal Sensor Probe)

Strictly read-only, pure-IL (`net6.0`, `<RollForward>Major</RollForward>`, no R2R) managed probe for Experiment E1: testing whether Samsung Ark Gen 2 TVS exposes distinct per-sub PC wire timings (`IAVControl.GetResolution` / `ISourceControl` / `ISignalSubscriber`) and live focus/layout state (`MultiviewAPI`) from a standalone root `.NET` process.

## Hard Safety Contract

- **Zero mutators in IL:** Allowed TVService calls are `TVServiceAPI.Instance()`, `CreateAVControl`, `CreateSourceControl`, `CreateVideoControl`, `CreateSignalSubscriber`, `IAVControl.GetResolution`, `ResolutionInformation` getters, `ISourceControl.{GetCurrentSourceInfo,GetSourceState}`, `IVideoControl.{GetSRCSize,GetSize,GetPictureSize}`, `ISignalSubscriber.{Subscribe,Unsubscribe}`, and `IDisposable.Dispose`. Allowed MultiviewAPI calls are `Create`, `GetMode`, `GetCurrentLayoutId`, `GetNextLayoutId`, `GetFocusedAppid`, `IsLayoutControlMode`, and `Destroy`.
- **Zero `Set*`, `CreateZoom*`, `CreateGameBarZoom*`, `Delete*`, `Mute*`, `Deactivate*`, `Reapply*`, `Reset*`, `Save*`, or `Stop*` calls anywhere in IL.**
- **Zero persistent writes, mounts, or service restarts.**

## Modes

- `poll`: iterates `Profile.Main(1)` subs `0..3`, `Profile.PIP(101)` subs `0..1`, and `Profile.Dual(201)` subs `0..1`. For each handle, calls `IAVControl.GetResolution` (enum int+name + all 18 `ResolutionInformation` properties), `ISourceControl.{GetCurrentSourceInfo,GetSourceState}`, and `IVideoControl.{GetSRCSize,GetSize,GetPictureSize}`. Then probes `Tizen.TV.Multiview.MultiviewAPI` (`Create`, `GetMode`, `GetCurrentLayoutId`, `GetNextLayoutId`, `GetFocusedAppid`, `IsLayoutControlMode`, `Destroy`). Ends with `TIMING_DONE` (exit `0`).
- `listen <10..120>`: validates integer bounds `10..120` BEFORE printing `PROBE_START`, registering `AssemblyLoadContext.Resolving`, or touching TVService (invalid args exit `2`). Subscribes `Profile.Main` subs `0..3` to `SignalType` IDs `26, 28, 29, 66, 73, 82, 128, 190` via `TVServiceAPI.Instance().CreateSignalSubscriber(callback)`. Prints `SUB_OK`/`SUB_EX` per `(sub, type)`, then `LISTEN_READY subs=<n> secs=<secs>` (or `LISTEN_UNSUPPORTED <reason>` if creation fails or 0 subscriptions succeed). Logs every callback with `elapsed_ms`, `type`, `profile`, `screen`, and all 4 `SignalData` union views (`ll`, `l[0..1]`, `s[0..3]`, `c[0..7]`) while keeping subscriber and delegate rooted; unsubscribes all registered pairs in `finally` (note: `ISignalSubscriber` is not `IDisposable` and concrete `SignalSubscriber.Dispose()` throws `NotImplementedException` in pinned `TVService.dll`). Ends with `UNSUB_SUMMARY`, `LISTEN_SUMMARY`, `TIMING_DONE` (exit `0`).
  - **Main-loop caveat (`TVServiceAPI.cs:63`):** `TVServiceAPI()` constructs `TVServiceAPIConnection(..., setupWithMainLoop: true)`. If `libtvs-api-lite.so` requires a GLib/Ecore main loop rather than an internal IPC thread to dispatch callbacks, `listen` will still complete cleanly with `callbacks=0` without hanging, distinguishing main-loop dependency from missing events.

## Reproducible Build

```bash
python3 impl/g4/timing-probe/build_timing_probe.py
```

Extracts and hash-verifies pinned reference assemblies from `sessions/pull-02.out/share-mv.tar.gz`:
- `Tizen.TV.Broadcast.TVService.dll` (`278016` B, `c20adac85b302c968013bbb3fd78923827b5a70f62f8fc5ac0befe5dce4137b0`)
- `Tizen.TV.Multiview.dll` (`16896` B, `423a93e63b55c0e0082f5c5e2cfb2a66450d9e23740a6e6e9e0f67d60aa07041`)

Double-builds into two isolated temp directories, asserts byte identity, verifies `impl/g4/probe/{out,out2}` remain untouched, and writes `impl/g4/timing-probe/out/{TvsTimingProbe.dll,TvsTimingProbe.runtimeconfig.json}`.

## Gated Sessions (Prepared, Host-Only)

- `impl/s-timing-poll.txt` (marker `0:PROBE_POLL_OK`)
- `impl/s-timing-listen.txt` (marker `0:TIMING_LISTEN_OK`, `listen 90`)
- Serve directory (Windows PC1, supervised foreground only, never concurrent with other servers): `impl/g4/timing-probe/out` on `192.0.2.20:8734`.
