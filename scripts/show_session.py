#!/usr/bin/env python3
"""Print a root session log (written by run-root.ps1) command by command.

The log holds two header lines, the root tool's text report (a header block
and a `commands:` list in a YAML-like layout) and one trailer line. Each
command is shown with its exit code, timing and captured stdout/stderr. The
log is untrusted output from the monitored device: it is only printed.

Usage:
    python3 -I show_session.py <session.log> [--only N[,N...]] [--max CHARACTERS] [--out DIR]
                                  [--raw N:STREAM FILE]
    STREAM is stdout or stderr. --out writes every stream to DIR/<n>.<stream>.
"""
import argparse
import re
import sys
from pathlib import Path

KEY = re.compile(r"^    (exit code|timed out|stdout|stderr): ?(.*)$")
ITEM = re.compile(r"^  - command: (.*)$")


def parse(text):
    lines = text.splitlines()
    header, commands = [], []
    index = 0
    while index < len(lines) and lines[index] != "commands:":
        header.append(lines[index])
        index += 1
    index += 1
    current = None
    field = None
    while index < len(lines):
        line = lines[index]
        item, key = ITEM.match(line), KEY.match(line)
        if item:
            current = {"command": item.group(1), "stdout": "", "stderr": "", "exit code": "", "timed out": ""}
            commands.append(current)
            field = None
        elif key and current is not None:
            name, inline = key.group(1), key.group(2)
            current[name] = inline
            field = name if name in ("stdout", "stderr") and inline else None
        elif field is not None:
            # The tool prints a multi-line stream as its first line after the
            # key and the remaining lines unindented.
            current[field] += "\n" + line
        index += 1
    return header, commands


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("log")
    parser.add_argument("--only", help="show just these command numbers (1-based)")
    parser.add_argument("--max", type=int, default=20000, help="truncate each stream to this many characters")
    parser.add_argument("--out", help="write every captured stream to this directory as <n>.<stream>")
    parser.add_argument("--raw", nargs=2, metavar=("N:STREAM", "FILE"), action="append", default=[],
                        help="write one captured stream (stdout or stderr) undecorated to a file")
    args = parser.parse_args()
    text = Path(args.log).read_bytes().decode("utf-8-sig", "replace")
    header, commands = parse(text)
    if not commands:
        print(text[:4000])
        return "no commands found in the log"
    for target, destination in args.raw:
        number, _, stream = target.partition(":")
        Path(destination).write_text(commands[int(number) - 1][stream], encoding="utf-8", newline="")
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        for number, command in enumerate(commands, 1):
            for stream in ("stdout", "stderr"):
                (out / f"{number}.{stream}").write_text(command[stream], encoding="utf-8", newline="")
    if args.raw or args.out:
        print(f"{len(commands)} command(s) parsed")
        return 0
    for line in header:
        print(line)
    selected = {int(value) for value in args.only.split(",")} if args.only else None
    for number, command in enumerate(commands, 1):
        if selected and number not in selected:
            continue
        print(f"\n===== command {number}  exit={command['exit code'] or '?'} timed_out={command['timed out'] or '?'} =====")
        print(f"$ {command['command']}")
        for stream in ("stdout", "stderr"):
            value = command[stream]
            if value:
                shown = value if len(value) <= args.max else value[:args.max] + f"\n... [{len(value) - args.max} more characters]"
                print(f"--- {stream} ({len(value)} chars) ---\n{shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
