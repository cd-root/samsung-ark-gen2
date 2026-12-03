#!/usr/bin/env python3
"""Print a root session report written by arkroot.py.

Usage:
    python3 -I show_report.py <session.out dir or report.json> [--only N[,N...]]
                                                    [--max CHARACTERS] [--pulls]
"""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path")
    parser.add_argument("--only", help="show just these command numbers (1-based)")
    parser.add_argument("--max", type=int, default=20000)
    parser.add_argument("--pulls", action="store_true", help="show only the pull summary")
    args = parser.parse_args()
    path = Path(args.path)
    if path.is_dir():
        reports = sorted(path.glob("report-*.json"))
        if not reports:
            return f"no report in {path}"
        path = reports[-1]
    report = json.loads(path.read_text(encoding="utf-8"))
    print(f"report: {path.name}  tv={report.get('tv')}  runtime={report.get('runtime')}")
    print("identity:", json.dumps(report.get("identity")))
    print(f"staging_cleaned={report.get('staging_cleaned')} system_files_unchanged={report.get('system_files_unchanged')} "
          f"errors={report.get('errors')}")
    for pulled in report.get("pulls", []):
        print(f"pull: {json.dumps(pulled)}")
    if args.pulls:
        return 0
    selected = {int(value) for value in args.only.split(",")} if args.only else None
    for number, command in enumerate(report.get("commands", []), 1):
        if selected and number not in selected:
            continue
        print(f"\n===== command {number}  exit={command.get('exit_code')} timed_out={command.get('timed_out')} "
              f"{command.get('error', '')} =====")
        print(f"$ {command['command']}")
        for stream in ("stdout", "stderr"):
            value = command.get(stream) or ""
            if value:
                shown = value if len(value) <= args.max else value[:args.max] + f"\n... [{len(value) - args.max} more characters]"
                print(f"--- {stream} ({len(value)} chars) ---\n{shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
