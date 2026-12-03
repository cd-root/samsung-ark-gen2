#!/usr/bin/env python3
"""Top-level launcher script for the Samsung Ark Gen 2 capture-card microagent."""

from __future__ import annotations

from pathlib import Path
import sys

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from capture_agent.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
