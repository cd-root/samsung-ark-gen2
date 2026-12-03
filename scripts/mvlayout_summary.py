#!/usr/bin/env python3
"""Summarize Samsung Multi View layout-definition JSON files.

Each file maps a layout id to a definition holding a nested unit-grid
`Layout` tree (240x135 for a 16:9 screen), a `ScreenInfo` table with the
position and size of every screen, and an `ActionMap` of transitions to
other layouts. This prints one line per layout with its screens as
`x,y w x h` so the available arrangements can be compared at a glance.

Usage:
    python3 -I mvlayout_summary.py <layout.json>... [--actions] [--filter TEXT]
"""
import argparse
import json
import sys
from pathlib import Path


def ratio(w, h):
    return w / h if h else 0.0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+")
    parser.add_argument("--actions", action="store_true", help="also print each layout's ActionMap")
    parser.add_argument("--filter", default="", help="only layouts whose id or style contains this text")
    args = parser.parse_args()
    for name in args.files:
        path = Path(name)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as error:
            print(f"{path}: unreadable: {error}")
            continue
        print(f"===== {path}  ({len(data)} layouts) =====")
        for layout_id, entry in data.items():
            if not isinstance(entry, dict):
                continue
            text = f"{layout_id} {entry.get('LegacyStyle', '')}".lower()
            if args.filter and args.filter.lower() not in text:
                continue
            info = entry.get("ScreenInfo", {})
            screens = []
            for key in sorted(info, key=lambda k: (len(k), k)):
                item = info[key]
                pos, size = item.get("Position", {}), item.get("Size", {})
                w, h = size.get("w", 0), size.get("h", 0)
                screens.append(f"{key[-1]}:{pos.get('x', '?')},{pos.get('y', '?')} {w}x{h}"
                               f"{'' if item.get('ScreenRotationType', 'Landscape') == 'Landscape' else ' ' + item['ScreenRotationType']}"
                               f"{'' if item.get('ScreenSizeType', 'Medium') == 'Medium' else ' ' + item['ScreenSizeType']}"
                               f" r={ratio(w, h):.2f}")
            print(f"  {layout_id:<34} style={entry.get('LegacyStyle', '?'):<22} {entry.get('RotationType', '?'):<9} "
                  f"{entry.get('ScreenSizeType', entry.get('LayoutSizeType', '?')):<8} {' | '.join(screens)}")
            if args.actions:
                for action, target in (entry.get("ActionMap") or {}).items():
                    print(f"        {action} -> {target}")


if __name__ == "__main__":
    sys.exit(main())
