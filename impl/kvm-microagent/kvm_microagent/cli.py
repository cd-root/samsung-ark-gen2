"""Command-line interface for offline simulation and config validation (zero device access)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .rules import load_config
from .simulator import load_trace, run_trace


def _format_summary(results, as_json: bool) -> str:
    if as_json:
        payload = []
        for r in results:
            p = r.plan
            payload.append(
                {
                    "step": r.step_index,
                    "timestamp_ms": p.timestamp_ms,
                    "label": r.label,
                    "outcome": p.outcome.value,
                    "rule": p.matched_rule_id,
                    "reason": p.reason,
                    "monitor_after": {
                        "multiview_on": r.monitor_after.multiview_on,
                        "layout_id": r.monitor_after.layout_id,
                        "slots": list(r.monitor_after.slots),
                        "focused_screen": r.monitor_after.focused_screen,
                        "single_input_source": r.monitor_after.single_input_source,
                        "usb_upstream": r.monitor_after.usb_upstream,
                    },
                    "scaler_fill": {k: v.value for k, v in p.scaler_fill_by_source.items()},
                    "actions": [
                        {
                            "category": a.category,
                            "action_type": a.action_type,
                            "entry_point": a.entry_point,
                            "verified_live": a.verified_live,
                            "dry_run_command": a.dry_run_command,
                        }
                        for a in p.actions
                    ],
                    "warnings": list(p.warnings),
                }
            )
        return json.dumps(payload, indent=2)

    lines: List[str] = []
    for r in results:
        p = r.plan
        cls_summary = ", ".join(
            f"{src}={c.aspect_class.value}({c.timing.width}x{c.timing.height}@{c.timing.refresh_hz})"
            for src, c in p.classifications.items()
        )
        lines.append(
            f"[{r.step_index:02d} t={p.timestamp_ms:>6d}ms] {r.label}\n"
            f"  timings : {cls_summary}\n"
            f"  outcome : {p.outcome.value} (rule={p.matched_rule_id or '-'}, reason={p.reason})"
        )
        if p.scaler_fill_by_source:
            sf = ", ".join(f"{k}={v.value}" for k, v in p.scaler_fill_by_source.items())
            lines.append(f"  scaler  : {sf}")
        for act in p.actions:
            lines.append(
                f"  action  : [{act.category}] {act.action_type} (live_verified={act.verified_live})\n"
                f"            cmd: {act.dry_run_command}"
            )
        for w in p.warnings:
            lines.append(f"  warning : {w}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kvm_microagent",
        description="Samsung Ark Gen 2 built-in KVM/Multi View microagent (offline dry-run & simulator).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-config", help="Validate a JSON rule config file.")
    p_val.add_argument("--config", required=True, type=Path)

    p_sim = sub.add_parser("simulate", help="Run an offline trace simulation in dry-run mode.")
    p_sim.add_argument("--config", required=True, type=Path)
    p_sim.add_argument("--trace", required=True, type=Path)
    p_sim.add_argument("--json", action="store_true", help="Emit JSON output.")

    args = parser.parse_args(argv)
    if args.command == "validate-config":
        cfg = load_config(args.config)
        print(
            f"CONFIG_OK name={cfg.name} armed={cfg.armed} sources={list(cfg.sources)} "
            f"rules={len(cfg.rules)} debounce_ms={cfg.debounce_ms} "
            f"no_signal_debounce_ms={cfg.no_signal_debounce_ms}"
        )
        return 0

    if args.command == "simulate":
        cfg = load_config(args.config)
        if cfg.armed:
            print("ERROR: simulate refuses armed=true configs; keep dry-run armed=false.", file=sys.stderr)
            return 2
        trace = load_trace(args.trace)
        results = run_trace(cfg, trace)
        print(_format_summary(results, as_json=args.json))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
