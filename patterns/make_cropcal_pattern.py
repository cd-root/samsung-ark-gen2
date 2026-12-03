#!/usr/bin/env python3
"""Generate deterministic 3840x1080 crop-quantification test pattern.

Stdlib-only PNG generator (zlib + struct) with a built-in 5x7 bitmap font.
Output: patterns/pattern_3840x1080_cropcal.png

Features:
- Black background (0, 0, 0)
- Vertical tick lines every 100 px (thin dim gray) and stronger white lines every 500 px
- Staggered top & bottom numeric x-coordinate labels (0, 100, ..., 3800) at 35 px tall
  (white on black, inset at edges so 0 and 3800 are never clipped)
- Leftmost 20 px solid red column (x=0..19), rightmost 20 px solid blue column (x=3820..3839)
- Center vertical line at x=1920 (green, 3 px wide) and horizontal center line at y=540 (thin gray)
- 1 px white border rectangle inset by 1 px (x=1..3838, y=1..1078)
- Top-center block title: 'CROPCAL 3840'
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

WIDTH = 3840
HEIGHT = 1080

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
DIM_GRAY = (96, 96, 96)
MID_GRAY = (140, 140, 140)
RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)

FONT_5X7: dict[str, tuple[str, ...]] = {
    "0": (
        "01110",
        "10001",
        "10011",
        "10101",
        "11001",
        "10001",
        "01110",
    ),
    "1": (
        "00100",
        "01100",
        "00100",
        "00100",
        "00100",
        "00100",
        "01110",
    ),
    "2": (
        "01110",
        "10001",
        "00001",
        "00110",
        "01000",
        "10000",
        "11111",
    ),
    "3": (
        "01110",
        "10001",
        "00001",
        "00110",
        "00001",
        "10001",
        "01110",
    ),
    "4": (
        "00010",
        "00110",
        "01010",
        "10010",
        "11111",
        "00010",
        "00010",
    ),
    "5": (
        "11111",
        "10000",
        "11110",
        "00001",
        "00001",
        "10001",
        "01110",
    ),
    "6": (
        "00110",
        "01000",
        "10000",
        "11110",
        "10001",
        "10001",
        "01110",
    ),
    "7": (
        "11111",
        "00001",
        "00010",
        "00100",
        "01000",
        "01000",
        "01000",
    ),
    "8": (
        "01110",
        "10001",
        "10001",
        "01110",
        "10001",
        "10001",
        "01110",
    ),
    "9": (
        "01110",
        "10001",
        "10001",
        "01111",
        "00001",
        "00010",
        "01100",
    ),
    "A": (
        "01110",
        "10001",
        "10001",
        "11111",
        "10001",
        "10001",
        "10001",
    ),
    "C": (
        "01110",
        "10001",
        "10000",
        "10000",
        "10000",
        "10001",
        "01110",
    ),
    "L": (
        "10000",
        "10000",
        "10000",
        "10000",
        "10000",
        "10000",
        "11111",
    ),
    "O": (
        "01110",
        "10001",
        "10001",
        "10001",
        "10001",
        "10001",
        "01110",
    ),
    "P": (
        "11110",
        "10001",
        "10001",
        "11110",
        "10000",
        "10000",
        "10000",
    ),
    "R": (
        "11110",
        "10001",
        "10001",
        "11110",
        "10100",
        "10010",
        "10001",
    ),
    " ": (
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
    ),
}


class Canvas:
    """RGB canvas backed by PNG-filtered scanline buffer (filter byte 0 per row)."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.stride = 1 + width * 3
        self.buf = bytearray(height * self.stride)

    def fill_rect(
        self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]
    ) -> None:
        """Fill half-open rectangle [x0, x1) x [y0, y1)."""
        x0 = max(0, x0)
        y0 = max(0, y0)
        x1 = min(self.width, x1)
        y1 = min(self.height, y1)
        if x0 >= x1 or y0 >= y1:
            return
        span = bytes(color) * (x1 - x0)
        start_col = 1 + x0 * 3
        end_col = 1 + x1 * 3
        stride = self.stride
        buf = self.buf
        for y in range(y0, y1):
            row = y * stride
            buf[row + start_col : row + end_col] = span

    def draw_rect_outline(
        self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]
    ) -> None:
        """Draw 1px outline around half-open rectangle [x0, x1) x [y0, y1)."""
        self.fill_rect(x0, y0, x1, y0 + 1, color)
        self.fill_rect(x0, y1 - 1, x1, y1, color)
        self.fill_rect(x0, y0, x0 + 1, y1, color)
        self.fill_rect(x1 - 1, y0, x1, y1, color)

    def text_width(self, text: str, sx: int, gap: int) -> int:
        if not text:
            return 0
        return len(text) * (5 * sx) + (len(text) - 1) * gap

    def draw_text(
        self,
        text: str,
        x: int,
        y: int,
        color: tuple[int, int, int],
        sx: int = 5,
        sy: int = 5,
        gap: int = 5,
    ) -> None:
        cx = x
        for ch in text:
            glyph = FONT_5X7[ch]
            for gy, row in enumerate(glyph):
                py0 = y + gy * sy
                py1 = py0 + sy
                for gx, bit in enumerate(row):
                    if bit == "1":
                        px0 = cx + gx * sx
                        self.fill_rect(px0, py0, px0 + sx, py1, color)
            cx += 5 * sx + gap

    def to_png_bytes(self) -> bytes:
        def chunk(chunk_type: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
            return (
                struct.pack(">I", len(data))
                + chunk_type
                + data
                + struct.pack(">I", crc)
            )

        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        idat = zlib.compress(bytes(self.buf), level=9)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat)
            + chunk(b"IEND", b"")
        )


def build_pattern() -> Canvas:
    c = Canvas(WIDTH, HEIGHT)

    # 1. Horizontal center line (thin gray, drawn first so columns/ticks/center win)
    c.fill_rect(0, HEIGHT // 2, WIDTH, HEIGHT // 2 + 1, DIM_GRAY)

    # 2. Vertical tick lines every 100 px (2 px thin dim gray) and 500 px (3 px white)
    for x in range(100, WIDTH, 100):
        if x % 500 == 0:
            c.fill_rect(x - 1, 0, x + 2, HEIGHT, WHITE)
        else:
            c.fill_rect(x, 0, x + 2, HEIGHT, DIM_GRAY)

    # 3. Leftmost 20 px solid red column, rightmost 20 px solid blue column
    c.fill_rect(0, 0, 20, HEIGHT, RED)
    c.fill_rect(WIDTH - 20, 0, WIDTH, HEIGHT, BLUE)

    # 4. Center vertical line at x=1920 (green, 3 px wide so it survives 2:1 squeeze)
    cx = WIDTH // 2
    c.fill_rect(cx - 1, 0, cx + 2, HEIGHT, GREEN)

    # 5. Numeric labels at top AND bottom for every 100 px tick (0, 100, ..., 3800)
    #    Digits are 5*5 = 25 px wide, 7*5 = 35 px tall (>= 28 px requirement).
    #    Even hundreds sit on Row 1, odd hundreds on Row 2 (200 px spacing per row).
    sx, sy, gap = 5, 5, 5
    glyph_h = 7 * sy  # 35 px
    pad_x, pad_y = 4, 4

    top_row1_y = 14
    top_row2_y = 62
    bot_row2_y = HEIGHT - 62 - glyph_h  # 983
    bot_row1_y = HEIGHT - 14 - glyph_h  # 1031

    for idx, x in enumerate(range(0, 3801, 100)):
        label = str(x)
        tw = c.text_width(label, sx=sx, gap=gap)
        if x == 0:
            lx = 26  # Inset right of 20 px red column
        elif x == 3800:
            lx = WIDTH - 26 - tw  # Inset left of 20 px blue column
        else:
            lx = x - tw // 2

        even = (idx % 2) == 0
        is_major = (x % 500 == 0) and (x != 0)
        for ly in (
            top_row1_y if even else top_row2_y,
            bot_row1_y if even else bot_row2_y,
        ):
            bx0, by0 = lx - pad_x, ly - pad_y
            bx1, by1 = lx + tw + pad_x, ly + glyph_h + pad_y
            c.fill_rect(bx0, by0, bx1, by1, BLACK)
            if is_major:
                c.draw_rect_outline(bx0, by0, bx1, by1, MID_GRAY)
            c.draw_text(label, lx, ly, WHITE, sx=sx, sy=sy, gap=gap)

    # 6. Top-center block title: 'CROPCAL 3840'
    title = "CROPCAL 3840"
    tsx, tsy, tgap = 6, 5, 6
    title_w = c.text_width(title, sx=tsx, gap=tgap)
    title_h = 7 * tsy
    tx = cx - title_w // 2
    ty = 122
    c.fill_rect(tx - 10, ty - 8, tx + title_w + 10, ty + title_h + 8, BLACK)
    c.draw_rect_outline(tx - 10, ty - 8, tx + title_w + 10, ty + title_h + 8, MID_GRAY)
    c.draw_text(title, tx, ty, WHITE, sx=tsx, sy=tsy, gap=tgap)

    # 7. 1 px white border rectangle inset by exactly 1 px (x=1..3838, y=1..1078)
    c.draw_rect_outline(1, 1, WIDTH - 1, HEIGHT - 1, WHITE)

    return c


def main(argv: list[str]) -> int:
    default_out = Path(__file__).resolve().parent / "pattern_3840x1080_cropcal.png"
    out_path = Path(argv[1]) if len(argv) > 1 else default_out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    png_bytes = build_pattern().to_png_bytes()
    out_path.write_bytes(png_bytes)
    print(f"wrote {out_path} ({len(png_bytes)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
