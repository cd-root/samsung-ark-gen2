# Samsung Ark Gen 2 Capture-Card Window-Layout Microagent

A lightweight, stdlib-only Python 3 + Win32 `ctypes` microagent for Windows that monitors a capture card's detected video input resolution/aspect/refresh rate and automatically moves and resizes the capture viewer window (and optional companion host windows) into configured screen slots.

Designed for the Samsung Odyssey Ark Gen 2 (`3840x2160`) two-PC stacked-view workflow—such as `3840x1080` top/bottom ultrawide slots, quadrants, Picture-in-Picture (PiP), and full-4K views—with defaults and examples tailored to an **Elgato HDMI 4K Pro** (PCIe Game Capture 4K Pro class device) presented to Windows and **OBS Studio** as a **DirectShow** video capture source, while remaining fully data-driven and hardware-agnostic.

> **Hardware status note**: No PCIe/USB Elgato 4K Pro capture device is currently enumerated on PC1; the Elgato 4K Pro is planned hardware and has **not** been tested live on this machine. The agent starts safely when no matching capture device is present and never opens or claims a capture pin.

---

## 1. Purpose & Key Capabilities

- **Primary documented viewer workflow (OBS Studio + Elgato 4K Pro)**:
  - Add the Elgato 4K Pro as a **Video Capture Device (DirectShow)** source in **OBS Studio** (`obs64.exe`).
  - Open an OBS **Windowed Projector (Source)** (or **Windowed Projector (Preview)**) for that source.
  - Default `windows.primary` selector targets `obs64.exe` Windowed Projector windows while explicitly excluding the main OBS Studio control window (`exclude_title_regex: "^OBS\\s+\\d"`) and failing closed (`on_multiple: "fail_closed"`) if multiple projectors match.
- **Non-invasive capture-device presence check (`device_discovery.py`)**:
  - Read-only Windows registry metadata inspection (`KSCATEGORY_VIDEO_CAPTURE` and DirectShow `CLSID_VideoInputDeviceCategory`) matching configurable friendly-name patterns (`Elgato.*4K\s*Pro`, `Game\s*Capture\s*4K\s*Pro`, `Elgato.*Game\s*Capture`) while explicitly ignoring **`OBS Virtual Camera`**.
  - **Never** opens a DirectShow filter, device handle, or capture pin (will never contend with OBS Studio for exclusive device access).
  - Safe startup when the Elgato 4K Pro is absent: logs `CAPTURE_DEVICE_ABSENT` and continues waiting safely for the viewer window and signal.
- **Pluggable resolution probes**: `json_file`, `log_tail` (with glob, rotation, and `%ENVVAR%` path expansion), `window_title`, `window_client` (fallback with feedback-loop suppression), `command`, `http_json`, `replay`, and prioritized `chain` probes.
- **Data-driven layout engine**: exact/range resolution rules, aspect-ratio strings/floats with relative tolerance, refresh-rate bounds, priority ordering + optional fallback rule, multi-monitor selectors (`primary`, `index`, `device_name`, `resolution`, `window`), pixel or normalized slots, `work_area` vs `bounds`, padding, 9-point alignment, edge snapping, negative-origin-safe clamping, DWM/client frame compensation, and four aspect modes (`fit`, `fill`, `stretch`, `passthrough`).
- **Companion window coordination**: optionally move secondary windows (e.g., host PC workspace) to complementary slots when the capture input changes so PC1/PC2 views can swap top/bottom or yield for full-screen / PiP layouts.
- **Safe transition controller**: debounce (sample count + minimum duration), move cooldown, pixel no-op tolerance, transition-only moves (never fights manual user repositions), active drag detection + post-drag cooldown, hung/cloaked/minimized/maximized safety guards, UIPI `ERROR_ACCESS_DENIED` exponential backoff, missing-window exponential backoff + restart recovery, fail-closed ambiguous window targeting, pre-agent rollback snapshots (`--restore-on-exit`), verified PID-file lifecycle + graceful stop channel, and validated config hot-reload.
- **Structural dry-run safety**: `--dry-run` wraps the backend in `DryRunGuardBackend` and prevents `Win32WindowBackend` from binding mutating Win32 APIs (`SetWindowPos`, `ShowWindow`, `SetWindowPlacement`).

---

## 2. Architecture & Internal Contracts

### Package Layout

```text
capture-agent/
  ark_capture_agent.py              # Top-level executable CLI wrapper
  run-capture-agent.cmd             # Windows CMD launcher (foreground / CLI passthrough)
  start-agent.ps1                   # PowerShell 5.1 launcher (validation, single-instance guard, foreground/background)
  stop-agent.ps1                    # PowerShell 5.1 graceful stop with full PID/identity verification
  config.ark-stacked.example.json   # Reference 3840x2160 Ark + Elgato 4K Pro + OBS Windowed Projector config
  simulation.ark-demo.example.json  # Self-contained deterministic simulation & replay scenario
  README.md                         # This document
  capture_agent/
    __init__.py                     # Package metadata (__version__ = "1.0.0")
    __main__.py                     # `python -m capture_agent` entrypoint
    models.py                       # Immutable domain models (Rect, FrameMargins, Resolution, ProbeReading, MonitorInfo, WindowInfo, MovePlan, WindowSnapshot)
    device_discovery.py             # Read-only capture device metadata check (Elgato 4K Pro patterns, excludes OBS Virtual Camera; never opens pins)
    config.py                       # Strict JSON parser (rejects duplicate keys, NaN/Infinity, unknown keys, bool-as-int, dangling refs)
    layout.py                       # Monitor selection, rule matching, slot resolution, aspect/align/snap/clamp, MovePlan builder
    probes.py                       # Uniform probe interface + 8 probe adapters + text/JSON resolution parsers
    window_backend.py               # WindowBackend ABC, DryRunGuardBackend, SimulatedWindowBackend, Win32WindowBackend (ctypes)
    lifecycle.py                    # PID file + stop-flag protocol + OS process identity verification (Win32 / Linux / Fake)
    controller.py                   # Stateful polling/debounce/cooldown/anti-fighting/rollback/hot-reload controller
    logging_utils.py                # Stdlib console + RotatingFileHandler logger (human-readable or JSON lines)
    cli.py                          # CLI parser, discovery commands, validation, simulation report, signal handling
  tests/
    __init__.py
    test_capture_agent.py           # Deterministic unit & scenario tests (no hardware/windows required)
```

### Contracts

1. **Configuration Contract (`capture_agent/config.py`)**
   - UTF-8 and UTF-8-with-BOM (`utf-8-sig`) JSON files are accepted.
   - Strict decoding rejects **duplicate keys** at any nesting level and **non-standard numeric constants** (`NaN`, `Infinity`, `-Infinity`).
   - Every section enforces an explicit key allowlist (`unknown key(s)` raises `ConfigError` with dotted/indexed path).
   - Booleans are never accepted where integers or floats are expected (`isinstance(val, bool)` is rejected).
   - All regex strings are compiled during load; invalid regexes fail fast with the offending config path.
   - Cross-reference integrity is enforced: `probe.window`, `slots.<name>.monitor`, `rules[i].slot`, `rules[i].companions.<win>`, and `signal_lost.slot` / `signal_lost.companions` must resolve to declared entities.
   - Paths support environment variable (`%APPDATA%`, `$HOME`) and `~` expansion; relative paths resolve against the configuration file's parent directory.

2. **Capture Device Presence Contract (`capture_agent/device_discovery.py`)**
   - Strictly read-only registry inspection (`winreg.KEY_READ`) on Windows (`HKLM\SYSTEM\CurrentControlSet\Control\DeviceClasses\{65e8773d-8f56-11d0-a3b9-00a0c9223196}` for active `Control\Linked == 1` WDM/KS capture interfaces and `HKLM\SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}\Instance` for registered DirectShow video input filters).
   - Classification applies `exclude_name_patterns` **first** (so `OBS Virtual Camera` is always ignored even with broad include patterns), then checks `present` devices against `friendly_name_patterns`.
   - Never opens device handles, DirectShow graphs, or capture pins.
   - When no matching device is enumerated, startup succeeds safely and logs `CAPTURE_DEVICE_ABSENT` (if `warn_if_absent: true`).

3. **Probe Contract (`capture_agent/probes.py`)**
   - Every probe implements `poll(ctx: ProbeContext) -> ProbeReading` and returns one of four statuses:
     - `"ok"` (requires a valid positive `Resolution(width, height, refresh_hz)`),
     - `"no_signal"` (authoritative signal loss),
     - `"unavailable"` (transiently absent / missing file / unparseable title / minimized window),
     - `"error"` (I/O, timeout, HTTP, non-zero exit, or malformed JSON failure).
   - `parse_resolution_text` recognizes common formats including `3840x1080`, `3840 × 1080`, `3840 x 1080 @ 59.94Hz`, `1920x1080p60`, `2560x1080 (120 fps)`, `width=1920 height=540 refresh=60`, and configurable/default no-signal phrases.
   - `parse_resolution_mapping` supports nested dot-paths (e.g., `"video.width"`), explicit `width`/`height` fields, `"resolution": "WxH"` or `[W, H]` or `{width, height}`, `0x0` as `"no_signal"`, and common status strings (`ok`, `locked`, `no_signal`, `disconnected`, etc.).
   - `ChainProbe` evaluates child probes in order, returning the first `"ok"`, optionally short-circuiting on `"no_signal"` (`stop_on_no_signal: true`), and otherwise surfacing the most informative non-ok status (`no_signal` > `error` > `unavailable`).

4. **Layout & Precedence Contract (`capture_agent/layout.py`)**
   - Only `enabled: true` rules participate.
   - Non-fallback rules are sorted by descending `priority`, with ties broken by declaration order in `rules`.
   - All criteria inside a rule's `match` block are ANDed together (`exact`, `width_min`/`width_max`, `height_min`/`height_max`, `aspect` ± relative `aspect_tolerance`, `aspect_min`/`aspect_max`, `refresh_min`/`refresh_max`). If refresh bounds are specified and the reading has `refresh_hz=None`, the rule does not match.
   - If no non-fallback rule matches, the single enabled `fallback: true` rule (if present) is selected.
   - **Geometry pipeline**:
     1. Select target `MonitorInfo` via `primary`, `index`, `device_name`/`device_name_regex`, `resolution` (±`tolerance_px`), or `window` (largest intersection with the window's outer rect).
     2. Choose monitor `work_area` (excludes taskbar) or full `bounds`.
     3. Resolve slot coordinates (`pixels` relative to monitor area origin or absolute virtual desktop coordinates when `monitor_relative: false`; `normalized` `0..1` fractions using origin+size rounding so adjacent halves meet cleanly without 1px seams) and inset by `padding`.
     4. Apply `aspect_mode`:
        - `fit`: largest aspect-preserving rectangle contained inside the slot.
        - `fill`: smallest aspect-preserving rectangle covering the entire slot (may extend outside slot unless clamped).
        - `stretch`: exact slot dimensions (ignores source aspect).
        - `passthrough`: source resolution pixels (or window's current size for companions without a video source).
     5. Apply 9-point `align` (`top-left`, `top-center`, `top-right`, `center-left`, `center`, `center-right`, `bottom-left`, `bottom-center`, `bottom-right`).
     6. Apply edge snapping within `snap_px` (to slot edges, and to display area edges when `clamp == "display"`).
     7. Apply `clamp` (`display`, `slot`, or `none`), supporting negative virtual-desktop coordinates (e.g., left/top secondary monitors).
     8. Expand desired visible/client rectangle outward by `FrameMargins` according to `frame_compensation` (`dwm` uses `DWMWA_EXTENDED_FRAME_BOUNDS`, `client` uses client-area margins, `none` uses raw outer bounds) to produce `MovePlan.apply_rect`.
     9. Mark `MovePlan.is_noop = True` when the window's effective rect already matches `desired_rect` within `agent.position_tolerance_px`, `topmost` matches (or is `null`), and the window does not need unmaximizing.

5. **Window Backend Contract (`capture_agent/window_backend.py`)**
   - `Win32WindowBackend` isolates all DLL loads (`user32`, `kernel32`, `dwmapi`, `shcore`) inside `__init__` so importing the package on Linux/WSL never fails.
   - Enables DPI awareness in descending order: `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` -> `SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)` -> `SetProcessDPIAware`.
   - Window filtering defaults exclude invisible, cloaked (`DWMWA_CLOAKED`), tool (`WS_EX_TOOLWINDOW`), owned (`GW_OWNER`), and zero-area non-minimized windows, and default to `on_multiple: "fail_closed"` to refuse moving ambiguous matches.
   - Window movement uses `SetWindowPos` with `SWP_NOACTIVATE | SWP_NOOWNERZORDER` (and `SWP_NOZORDER` when `topmost` is `null`), checks `IsWindow`, hung state (`IsHungAppWindow` / `SendMessageTimeoutW`), active move/size loop (`GetGUIThreadInfo` `GUI_INMOVESIZE`), and restores maximized windows with `SW_SHOWNOACTIVATE` (no focus stealing) when `restore_if_maximized: true`.
   - Restore uses `GetWindowPlacement` / `SetWindowPlacement` + `SetWindowPos`, and **verifies `(hwnd, pid, process_create_time, process_name)` identity** before touching a window so recycled HWNDs are never mutated.

6. **Controller State Machine & Error Handling (`capture_agent/controller.py`)**
   - **Debounce**: requires both `debounce_samples` consecutive identical candidate decisions AND `debounce_ms` elapsed time (bypassed only on `--once`). Separate `signal_lost.debounce_samples` / `signal_lost.debounce_ms` govern signal loss.
   - **Transition-only & anti-fighting**: once a `(rule, slot, width, height)` transition is committed, steady polls are no-ops. If the user manually drags/repositions the window afterward, the agent logs `USER_OVERRIDE_HOLD` and does **not** snap it back until a genuine resolution/rule transition, viewer restart, or config hot-reload occurs. While `is_user_dragging` is true (or within `user_drag_cooldown_ms` of drag release), pending moves are deferred without losing the pending transition.
   - **Cooldown**: `cooldown_ms` throttles back-to-back moves while preserving any pending transition until the cooldown expires.
   - **Missing target recovery**: enters exponential backoff (`missing_window_backoff_ms` doubling up to `missing_window_max_backoff_ms`), clears tracked HWND/committed state, and re-applies the active layout automatically when the viewer window returns.
   - **UIPI / elevation errors**: `ERROR_ACCESS_DENIED (5)` triggers exponential backoff with an actionable elevation-mismatch log rather than tight retry loops.
   - **Hot reload**: periodically checks config file `(mtime_ns, size)`; valid edits swap atomically and re-evaluate rules, while invalid edits log `CONFIG_RELOAD_ERROR` and keep the last-known-good config running.

7. **Dry-Run Guarantee**
   - When `--dry-run` (or `agent.dry_run: true`) is active:
     1. CLI wraps the backend in `DryRunGuardBackend`, whose `move_window` and `restore_window` never delegate to the inner backend.
     2. `Win32WindowBackend(dry_run=True)` does not bind `SetWindowPos`, `ShowWindow`, or `SetWindowPlacement`.
     3. PID files and log files are not written in dry-run/simulation CLI runs.
     4. Controller computes full `MovePlan`s and logs planned moves without modifying any window state.

---

## 3. Prerequisites & Installation

- **Windows 10 / 11 (x64)** for live window control (or **Linux / WSL2** for config validation, tests, and `--simulate` runs).
- **Python 3.10+** (verified on Python 3.13; **zero third-party runtime dependencies**—uses only the Python standard library and Win32 `ctypes`).
- **OBS Studio** (already installed on PC1; recommended viewer path via DirectShow Video Capture Device + Windowed Projector).
- **Windows PowerShell 5.1** (`powershell.exe`) for `start-agent.ps1` and `stop-agent.ps1` (optional; `run-capture-agent.cmd` and `python ark_capture_agent.py` work directly).
- `pytest` (optional, development/testing only).

No `pip install` or virtual environment is required to run the agent.

---

## 4. Configuration Schema Reference

See `config.ark-stacked.example.json` for the reference Ark Gen 2 + Elgato 4K Pro + OBS Studio Windowed Projector configuration and `simulation.ark-demo.example.json` for a self-contained replay scenario.

### Top-Level Sections

| Key | Required | Description |
|---|---|---|
| `schema_version` | Optional (`1`) | Schema version (must be `1`). |
| `agent` | Optional | Polling, debounce, cooldown, tolerance, backoff, reload, PID/stop files, safety guards. |
| `logging` | Optional | Log level (`DEBUG`/`INFO`/`WARNING`/`ERROR`), rotating file path/limits, `json_format`, `console`. |
| `monitors` | Optional | Named monitor selectors (defaults to `{"primary": {"selector": "primary"}}`). |
| `capture_device` | Optional | Read-only DirectShow/WDM device presence patterns (`enabled`, `friendly_name_patterns`, `exclude_name_patterns`, `warn_if_absent`). Defaults match Elgato 4K Pro variants and exclude `OBS Virtual Camera`. |
| `windows` | **Required** | Named window selectors; must include `"primary"`. Additional keys define optional companions. |
| `probe` | **Required** | Resolution probe definition (`json_file`, `log_tail`, `window_title`, `window_client`, `command`, `http_json`, `replay`, or `chain`). |
| `slots` | **Required** | Named screen region definitions (monitor, area, pixel/normalized geometry, aspect/align/snap/clamp/frame compensation). |
| `rules` | **Required** | Ordered/prioritized rules mapping detected resolutions/aspects/refresh rates to a primary slot + optional companion slots. At most one enabled `"fallback": true` rule. |
| `signal_lost` | Optional | Behavior on confirmed `no_signal`: `"action": "hold"` (default) or `"move_to_slot"` with target `"slot"` and optional `"companions"`. |
| `simulation` | Optional | Virtual `monitors`, `windows`, `capture_devices`, `tick_step_ms`, and `max_ticks` used by `--simulate`. |

### Notable Defaults (`agent`, `capture_device`, & `windows`)

- `agent.poll_interval_ms`: `500` (range `50..60000`)
- `agent.debounce_samples`: `2` (`1..50`), `agent.debounce_ms`: `600` (`0..60000`)
- `agent.cooldown_ms`: `1500` (`0..120000`)
- `agent.position_tolerance_px`: `4` (`0..500`)
- `agent.missing_window_backoff_ms`: `1000`, `agent.missing_window_max_backoff_ms`: `10000`
- `agent.hot_reload`: `true`, `agent.reload_check_interval_ms`: `2000`
- `agent.restore_on_exit`: `false`
- `agent.pid_file`: `"logs/capture-agent.pid"` (set `null` to disable), `agent.stop_file`: `"<pid_file>.stop"`
- `agent.skip_when_minimized`: `true`, `agent.skip_when_user_dragging`: `true`, `agent.user_drag_cooldown_ms`: `5000`
- `agent.hung_window_timeout_ms`: `250`
- `capture_device.enabled`: `true`, `warn_if_absent`: `true`, `friendly_name_patterns`: `["Elgato.*4K\\s*Pro", "Game\\s*Capture\\s*4K\\s*Pro", "Elgato.*Game\\s*Capture"]`, `exclude_name_patterns`: `["OBS\\s*Virtual\\s*Camera"]`
- `windows.<name>.on_multiple`: `"fail_closed"` (`"fail_closed"` | `"prefer_largest"` | `"first"`)
- `windows.<name>.exclude_cloaked / exclude_tool_windows / exclude_owned_windows / exclude_zero_area`: all `true` by default.

---

## 5. Probe Choices, OBS Studio Integration & Hardware Limitations

### Implemented Telemetry Probes (Available Now)

In `config.ark-stacked.example.json`, the default `chain` probe tries sources from most authoritative to least authoritative:

| Probe | Status | Best Use Case & Notes |
|---|---|---|
| `json_file` | **Implemented now** | Recommended highest-precision path when paired with a tiny OBS Lua/Python script (inside OBS) or user helper that writes `telemetry/capture-state.json` (`{"width": 3840, "height": 1080, "refresh_hz": 60, "status": "ok"}`). Supports `max_age_ms` staleness guard and dot-path keys. Silently returns `unavailable` if the file does not exist yet. |
| `log_tail` | **Implemented now** | Tails `%APPDATA%/obs-studio/logs/*.txt` (supports globs and log rotation). Uses configurable regex templates; **note**: exact OBS `dshow` log wording for Elgato 4K Pro mode switches must be confirmed once the card is installed, and OBS may not log every dynamic HDMI mode change unless the DirectShow source reinitializes. |
| `window_title` | **Implemented now** | Parses resolution/no-signal text from the viewer's title bar (zero external tooling if the viewer or a script puts `WxH` in the title). |
| `window_client` | **Implemented now** | Last-resort fallback with feedback-loop suppression (`ignore_after_agent_move_ms`, `self_move_tolerance_px`, committed-resolution latching). **Important caveat for OBS**: an OBS Windowed Projector normally scales video to fit its current window size rather than resizing its own window when HDMI resolution changes, so `window_client` alone will not detect HDMI mode changes in OBS unless another probe (`json_file` or `log_tail`) reports the change. |
| `command` | **Implemented now** | Runs an external user-supplied CLI helper (`shell=False`, bounded timeout, `CREATE_NO_WINDOW` on Windows) emitting JSON or `WxH` text. |
| `http_json` | **Implemented now** | Polls a user-supplied local HTTP(S) JSON endpoint with bounded timeout. |
| `replay` | **Implemented now** | Deterministic offline replay from inline `events` or a separate JSON file (used by `--simulate` and tests). |

### Optional / Future Integration (NOT Implemented Now)

- **OBS WebSocket v5**: OBS Studio on PC1 currently has **OBS WebSocket disabled** (and authentication enabled by default when turned on). Because this microagent is stdlib-only and must not assume WebSocket is enabled or hold OBS credentials, an OBS WebSocket client is **not** implemented here. If you later choose to enable OBS WebSocket v5 on `127.0.0.1`, you can either bridge OBS source dimensions into `json_file` (`telemetry/capture-state.json`) using a small sidecar script or add a dedicated WebSocket probe later.
- **No invented vendor SDK / endpoints**: This microagent does **not** talk to proprietary Elgato SDKs, invented local Elgato HTTP ports, or DirectShow capture pins directly (opening the capture pin directly risks taking an exclusive lock that blocks OBS Studio from capturing video).

---

## 6. Usage: Discovery, Validation, Start, Background, and Stop

### Discover Monitors, Windows, and Capture Devices (Read-Only)

Run from `host-kit\windows\capture-agent\`:

```cmd
run-capture-agent.cmd --list-monitors
run-capture-agent.cmd --list-windows --filter "Projector|OBS|Capture"
run-capture-agent.cmd --list-capture-devices --config config.ark-stacked.example.json
run-capture-agent.cmd --list-capture-devices --simulate simulation.ark-demo.example.json --json
```

- Use `--list-monitors` to confirm the Ark's physical resolution, device ID, and work area.
- Use `--list-windows` to verify the exact OBS Windowed Projector title (e.g., `Windowed Projector (Source) - Elgato 4K Pro`) so `windows.primary` matches unambiguously under `on_multiple: "fail_closed"`.
- Use `--list-capture-devices` to verify whether the Elgato 4K Pro is enumerated by Windows DirectShow/KS metadata (read-only; capture pins are never opened) and confirm `OBS Virtual Camera` is marked `IGNORED`.

### Validate a Configuration

```cmd
run-capture-agent.cmd --validate-config config.ark-stacked.example.json
run-capture-agent.cmd --validate-config simulation.ark-demo.example.json --json
```

### Dry-Run & Deterministic Simulation (Zero Window Mutations)

```cmd
:: Simulate full Ark stacked/swap/quadrant/PiP/fallback/signal-lost replay (dry-run; zero mutations)
run-capture-agent.cmd --simulate simulation.ark-demo.example.json --dry-run

:: Simulate with virtual window mutations tracked in-memory (still never touches real Windows windows)
run-capture-agent.cmd --simulate simulation.ark-demo.example.json

:: Dry-run against real Windows monitors/windows (reads real geometry, performs zero SetWindowPos calls)
run-capture-agent.cmd --config my-ark-config.json --dry-run --once
```

### Foreground & Background Startup (Windows PowerShell 5.1)

```powershell
# 1. Copy and tailor the example config for your OBS Projector / capture setup
Copy-Item .\config.ark-stacked.example.json .\config.local.json

# 2. Foreground dry-run test
.\start-agent.ps1 -Config .\config.local.json -DryRun

# 3. Foreground live run with restore-on-exit
.\start-agent.ps1 -Config .\config.local.json -RestoreOnExit

# 4. Background run (prefers pythonw.exe windowless; pre-validates config & checks PID file)
.\start-agent.ps1 -Config .\config.local.json -Background -RestoreOnExit
```

`start-agent.ps1` parameters: `-Config`, `-DryRun`, `-Once`, `-RestoreOnExit`, `-Background`, `-NoHotReload`, `-LogLevel <DEBUG|INFO|WARNING|ERROR>`, `-PythonPath <path>`.

### Graceful Stop (Verified Process Identity)

```powershell
# Preferred: PowerShell wrapper (checks PID + StartTime FILETIME + executable + CommandLine)
.\stop-agent.ps1 -Config .\config.local.json

# Optional escalation ONLY if graceful stop times out (re-verifies identity immediately prior to Stop-Process)
.\stop-agent.ps1 -Config .\config.local.json -TimeoutSeconds 15 -Force

# Cross-platform Python CLI equivalent
python .\ark_capture_agent.py --stop --config .\config.local.json
```

---

## 7. Logs, PID Files, and Restore-on-Exit Behavior

- **Logs**: Configured under `logging`. Uses `RotatingFileHandler` (`max_bytes`, `backup_count`) and optional console output, supporting either concise human-readable lines or structured single-line JSON (`json_format: true`). Parent directories are created automatically. File logging is disabled automatically during `--dry-run` and `--simulate`.
- **PID file & graceful stop channel**: Live daemon runs (non-`--once`, non-`--dry-run`) atomically write a JSON PID record (`pid`, `create_time`, `exe`, `cmdline`, `started_at`, `config_path`, `stop_file`) and refuse to start if another verified live agent already owns that PID file. Because background `pythonw.exe` processes have no console for `Ctrl+C`, `stop-agent.ps1` and `--stop` write a targeted UTF-8 JSON stop-flag file (`<pid_file>.stop`) that the controller checks on every poll/sleep tick, triggering clean exit, `--restore-on-exit`, and PID cleanup. If the PID was reused by a different process, `stop-agent.ps1` and `--stop` refuse with `IDENTITY_MISMATCH` and never kill an unrelated process.
- **Restore-on-exit**: When `--restore-on-exit` (or `agent.restore_on_exit: true`) is enabled, the controller captures a pre-agent `WindowSnapshot` (outer rect, `WINDOWPLACEMENT.rcNormalPosition`, minimized/maximized/topmost flags, plus `pid`, `process_name`, and `process_create_time`) the first time it moves each window. On clean exit (`Ctrl+C`, `SIGTERM`, or graceful stop file), it restores each tracked window only after verifying that the HWND still belongs to the same process instance.

---

## 8. Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `CAPTURE_DEVICE_ABSENT` warning on startup | Elgato 4K Pro is not installed/connected yet (or uses a different friendly name). | Expected when hardware is absent; the agent stays alive safely. Once installed, run `--list-capture-devices` and update `capture_device.friendly_name_patterns` if needed. |
| `AMBIGUOUS_TARGET` logged, window does not move | `windows.primary` matched multiple OBS Windowed Projectors under `on_multiple: "fail_closed"`. | Run `--list-windows --filter "Projector"`, then include your exact OBS source name in `windows.primary.title_regex`. |
| `ERROR_ACCESS_DENIED (5)` / `UIPI_ACCESS_DENIED` | OBS Studio is running elevated (Administrator) while capture-agent is non-elevated. | Run both OBS Studio and capture-agent at the same elevation level. |
| Window does not snap back after manual drag | Expected anti-fighting behavior (`SKIP_USER_DRAGGING`, `USER_OVERRIDE_COOLDOWN`, `USER_OVERRIDE_HOLD`). | Agent intentionally respects manual placement until the next genuine input resolution change (or config reload). |
| Window leaves a thin ~7px gap at monitor edges | Invisible Windows 10/11 DWM border margins. | Keep `frame_compensation: "dwm"` on slots (default). Use `"client"` if you want the inner video client area aligned instead. |
| Resolution changes in OBS aren't picked up by `window_client` | OBS Windowed Projector scales video inside a fixed window size rather than resizing itself. | Provide authoritative mode telemetry via `json_file` (e.g., an OBS Lua/Python script writing source width/height) or confirmed `log_tail` patterns. |
| `CONFIG_RELOAD_ERROR` after editing config | Typo, unknown key, duplicate key, or invalid regex in edited JSON. | Last-good config stays active; run `--validate-config <path>` to see the exact offending key path. |
| `stop-agent.ps1` reports `IDENTITY_MISMATCH` | Agent exited abnormally earlier and Windows reused its PID for another process. | Confirm the agent is not running, then delete the stale PID file manually. |

---

## 9. What Remains Unverifiable Until the Elgato HDMI 4K Pro Is Installed

Deterministic tests (`tests/test_capture_agent.py`), `--simulate --dry-run`, and read-only Windows host checks verify config validation, DirectShow metadata filtering (`OBS Virtual Camera` exclusion + safe absent startup), probe adapters, layout/aspect/offset/DWM math, controller debounce/cooldown/anti-fighting/rollback/hot-reload, PID-reuse defense, and dry-run barriers.

The following behaviors **cannot be verified until the physical Elgato HDMI 4K Pro is installed in PC1 and connected to PC2** and require live testing by the owner:

1. **Exact DirectShow / KS friendly name string** exposed by the Elgato 4K Pro driver on PC1 (verify via `--list-capture-devices` and refine `capture_device.friendly_name_patterns` if needed).
2. **EDID & custom ultrawide timing behavior at `3840x1080` (and `2560x1080` / `1920x540`)** on the Elgato 4K Pro HDMI input (whether the card accepts `3840x1080` natively, requires a custom EDID / Elgato 4K Capture Utility EDID mode, or letterboxes into `3840x2160`).
3. **Live format / resolution / refresh-rate reporting** in OBS Studio (`dshow` plugin logs or an OBS source-dimension Lua/Python script writing `telemetry/capture-state.json`), including whether dynamic HDMI mode switches update the DirectShow source size automatically or require a source reset.
4. **Real HDMI handshake blackout timing** to tune `debounce_samples`, `debounce_ms`, and `signal_lost` parameters.
5. **Live Win32 `SetWindowPos` / `SetWindowPlacement` behavior** on the actual OBS Windowed Projector window on the Samsung Ark Gen 2 (exact DWM margins, DPI scaling, and borderless vs titled projector behavior).
