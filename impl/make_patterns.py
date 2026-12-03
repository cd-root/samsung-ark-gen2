#!/usr/bin/env python3
"""Generate pixel-mapping test patterns for G1/G3 (PLAN v3 §7).

For each size: 1px border (top/left red, bottom/right green), 1px
checkerboard field, center crosshair (blue), corner labels of exact pixel
coordinates drawn as block text via PIL default font. Any resampling shows
as moire in the checkerboard; any crop eats the border; any letterbox shows
black beyond the border.
Sizes: 3840x1080 (spec), 3840x1088 + 3840x1072 (G3 branch 3A' 1:1 desktops).
Output: patterns/pattern_<W>x<H>.png  (display at 100%, no scaling)
"""
from PIL import Image, ImageDraw
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "patterns"
SIZES = [(3840, 1080), (3840, 1088), (3840, 1072)]

def make(w, h):
    img = Image.new("RGB", (w, h), (0, 0, 0))
    px = img.load()
    for y in range(h):
        for x in range(w):
            if (x + y) % 2 == 0:
                px[x, y] = (255, 255, 255)
    d = ImageDraw.Draw(img)
    d.line([(0, 0), (w - 1, 0)], fill=(255, 0, 0))          # top red
    d.line([(0, 0), (0, h - 1)], fill=(255, 0, 0))          # left red
    d.line([(0, h - 1), (w - 1, h - 1)], fill=(0, 255, 0))  # bottom green
    d.line([(w - 1, 0), (w - 1, h - 1)], fill=(0, 255, 0))  # right green
    cx, cy = w // 2, h // 2
    d.line([(cx, 0), (cx, h - 1)], fill=(0, 0, 255))
    d.line([(0, cy), (w - 1, cy)], fill=(0, 0, 255))
    # solid blocks with coordinates so a photo can be read
    for (x, y, label) in [(8, 8, f"0,0 {w}x{h}"), (w - 190, 8, f"{w-1},0"),
                          (8, h - 24, f"0,{h-1}"), (w - 190, h - 24, f"{w-1},{h-1}"),
                          (cx + 8, cy + 8, f"center {cx},{cy}")]:
        d.rectangle([x - 2, y - 2, x + 182, y + 14], fill=(0, 0, 0))
        d.text((x, y), label, fill=(255, 255, 0))
    p = OUT / f"pattern_{w}x{h}.png"
    img.save(p)
    print(f"wrote {p} ({p.stat().st_size} bytes)")

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for w, h in SIZES:
        make(w, h)
