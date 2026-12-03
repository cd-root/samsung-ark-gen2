# Samsung Odyssey Ark Gen 2: stacked Multi View research

Notes, plans, scripts and test harnesses from an investigation into showing two
stacked 3840x1080 PC inputs on a Samsung Odyssey Ark Gen 2 (3840x2160, Tizen),
one PC on top and one on the bottom.

Start with [`HANDOFF.md`](HANDOFF.md) (current state and conclusions), then
[`PLAN.md`](PLAN.md) and [`notes/`](notes/).

## What is here

| Path | Contents |
| --- | --- |
| `HANDOFF.md`, `PLAN.md` | Findings, decisions and the plan, including what was falsified |
| `notes/` | Firmware inventory, root access on the owner's own monitor, Multi View internals |
| `evidence/` | Hashes and inventory metadata of the firmware packages analysed (no firmware) |
| `impl/` | Layout generator, gate scripts, probes and the small C# patch and check tools (source only) |
| `scripts/` | Helper scripts used during the investigation |
| `patterns/` | Test patterns for measuring the crop and scaling behaviour |
| `host-kit/windows/capture-agent/` | A capture-card helper agent (Python, unfinished) |

## What is deliberately not here

- Samsung firmware, files pulled from the monitor, decompiled Samsung code and
  patched or original Samsung binaries (copyright; do not redistribute them).
- Third-party tools the work used (`samsung-tv-root`, Samsung `sdb`, CRU).
- Build output.

## Redactions

Local network addresses and the monitor's MAC addresses were replaced with
documentation placeholders (`192.0.2.x`, `xx:xx`). Some scripts pin hashes of
files or commands, so those pins will not match after redaction. The notes are
a record of the investigation, not a ready-to-run kit.

All device work was done on the author's own monitor. No license is attached.
