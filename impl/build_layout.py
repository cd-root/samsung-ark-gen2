#!/usr/bin/env python3
"""Build impl/MVLayout2Screen.stacked.json from the stock extracted file.

Only L_Screen2_DEFAULT_LL changes (PLAN v3 G3), as 13 scalar edits derived
FROM the stock entry (children deep-copied, only intended fields patched):
  root Layout LayoutTypes FlexH -> FlexV; children W/H/MiniMap_W ->
  240x68 (MiniMap 23) and 240x67 (MiniMap 23);
  ScreenInfo1 Position {0,0} Size {240,68}; ScreenInfo2 {0,68} {240,67}.
ScreenSizeType, ActionMap, LayoutParam and everything else stay stock.
Output written as bytes (LF, UTF-8) for a stable SHA-256.
"""
import copy, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "extracted/layouts/ARK/MVLayout2Screen.json"
DST = ROOT / "impl/MVLayout2Screen.stacked.json"
KEY = "L_Screen2_DEFAULT_LL"

def die(msg):
    sys.exit(f"FATAL: {msg}")

def main():
    import hashlib
    raw = SRC.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != "d4a4dedaf8e269d3e0cfb7480bfc47ec151a74a9e6f9c8c701245c55f4d788db":
        die(f"stock input sha256 {digest} != pinned device-verified stock")
    data = json.loads(raw.decode("utf-8-sig"))
    if KEY not in data:
        die(f"{KEY} not in {SRC}")
    e = data[KEY]
    if e["Layout"]["LayoutTypes"] != "FlexH":
        die(f"stock root LayoutTypes={e['Layout']['LayoutTypes']!r}, expected FlexH")
    kids = e["Layout"]["Layout"]
    if [c.get("Screen") for c in kids] != ["ScreenInfo1", "ScreenInfo2"]:
        die(f"stock children Screen order {[c.get('Screen') for c in kids]}")
    stock_actionmap = copy.deepcopy(e["ActionMap"])
    stock_params = [copy.deepcopy(c.get("LayoutParam")) for c in kids]
    stock_root_param = copy.deepcopy(e["Layout"].get("LayoutParam"))

    e["Layout"]["LayoutTypes"] = "FlexV"
    # Patch only the approved scalars on the stock-derived children (keeps
    # LayoutParam, LayoutTypes, Screen and any other stock keys intact).
    for child, h in zip(kids, (68, 67)):
        child["W"] = 240
        child["H"] = h
        child["MiniMap_W"] = 23  # UltraWide 240-wide leaf precedent: 23x6
    s1, s2 = e["ScreenInfo"]["ScreenInfo1"], e["ScreenInfo"]["ScreenInfo2"]
    s1["Position"]["x"] = 0; s1["Position"]["y"] = 0
    s1["Size"]["w"] = 240; s1["Size"]["h"] = 68
    s2["Position"]["x"] = 0; s2["Position"]["y"] = 68
    s2["Size"]["w"] = 240; s2["Size"]["h"] = 67

    if e["ActionMap"] != stock_actionmap:
        die("ActionMap changed")
    if [c.get("LayoutParam") for c in kids] != stock_params or e["Layout"].get("LayoutParam") != stock_root_param:
        die("LayoutParam changed")
    if e["ScreenInfo"]["ScreenInfo1"]["ScreenSizeType"] != "Medium" or e["ScreenInfo"]["ScreenInfo2"]["ScreenSizeType"] != "Medium":
        die("ScreenSizeType is not stock Medium")

    DST.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    print(f"wrote {DST} ({DST.stat().st_size} bytes)")

if __name__ == "__main__":
    main()
