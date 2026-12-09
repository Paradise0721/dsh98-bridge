#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate assets/dsh98.ico - a Win98-era, uncompressed DIB icon.

Design: a chamfered grey-blue plate with a classic 3D bevel, a silver-white
letter "D" and a bright-gold letter "S" threaded over / hanging from the lower
right corner.

Format contract (Win98 compatible, strictly uncompressed DIB frames):
  ICONDIR (6 bytes) + ICONDIRENTRY[n] (16 bytes each)
  each frame = BITMAPINFOHEADER (40 bytes, BI_RGB, 32 bpp, biHeight = 2 * h)
             + XOR bitmap (bottom-up BGRA rows, 4-byte aligned)
             + AND mask  (1 bpp, bottom-up, rows padded to 32 bits)

The generator is pure stdlib and deterministic; no external image library.

Usage:
    python tools/make_icon.py [--out assets/dsh98.ico] [--png preview.png]
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

RGB = tuple[int, int, int]

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------
OUTLINE: RGB = (13, 20, 32)
PLATE_HI_1: RGB = (220, 230, 248)
PLATE_LO_1: RGB = (38, 50, 74)
PLATE_HI_2: RGB = (175, 192, 222)
PLATE_LO_2: RGB = (62, 78, 110)
PLATE_FACE_TOP: RGB = (100, 120, 158)
PLATE_FACE_BOTTOM: RGB = (82, 100, 134)

SILVER: RGB = (232, 236, 245)
SILVER_HI: RGB = (255, 255, 255)
SILVER_LO: RGB = (174, 184, 204)
SILVER_LINE: RGB = (32, 42, 62)

GOLD: RGB = (255, 196, 0)
GOLD_HI: RGB = (255, 242, 168)
GOLD_LO: RGB = (214, 148, 0)
GOLD_LINE: RGB = (105, 70, 0)
GOLD_SHADOW: RGB = (74, 48, 0)

DROP_SHADOW: RGB = (43, 54, 80)


class Canvas:
    """Tiny RGBA canvas; pixels outside painted regions stay transparent."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.pixels: list[list[tuple[int, int, int, int]]] = [
            [(0, 0, 0, 0) for _ in range(width)] for _ in range(height)
        ]
        self.roles: list[list[str]] = [
            ["empty" for _ in range(width)] for _ in range(height)
        ]

    def set(self, x: int, y: int, color: RGB, role: str) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.pixels[y][x] = (color[0], color[1], color[2], 255)
            self.roles[y][x] = role


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def octagon(size: int, inset: int, chamfer: int) -> set[tuple[int, int]]:
    """Chamfered square (octagon) mask, used for the 3D plate.

    An inset of 0 is the 1 px dark outline; larger insets walk inward over the
    bevel layers.
    """
    x0, y0 = inset, inset
    x1, y1 = size - 1 - inset, size - 1 - inset
    pts: set[tuple[int, int]] = set()
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if x + y < x0 + y0 + chamfer:
                continue
            if (x1 - x) + (y - y0) < chamfer:
                continue
            if (x - x0) + (y1 - y) < chamfer:
                continue
            if (x1 - x) + (y1 - y) < chamfer:
                continue
            pts.add((x, y))
    return pts


def dilate(mask: set[tuple[int, int]], diagonal: bool = True) -> set[tuple[int, int]]:
    offsets = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    if diagonal:
        offsets += [(-1, -1), (1, -1), (-1, 1), (1, 1)]
    out: set[tuple[int, int]] = set()
    for x, y in mask:
        for dx, dy in offsets:
            out.add((x + dx, y + dy))
    return out


def shift(mask: set[tuple[int, int]], dx: int, dy: int) -> set[tuple[int, int]]:
    return {(x + dx, y + dy) for x, y in mask}


def holes(mask: set[tuple[int, int]], width: int, height: int) -> set[tuple[int, int]]:
    """Background pixels that are fully enclosed by the mask (letter counters)."""
    outside: set[tuple[int, int]] = set()
    stack: list[tuple[int, int]] = []
    for x in range(width):
        for y in (0, height - 1):
            if (x, y) not in mask and (x, y) not in outside:
                outside.add((x, y))
                stack.append((x, y))
    for y in range(height):
        for x in (0, width - 1):
            if (x, y) not in mask and (x, y) not in outside:
                outside.add((x, y))
                stack.append((x, y))
    while stack:
        x, y = stack.pop()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < width and 0 <= ny < height:
                if (nx, ny) not in mask and (nx, ny) not in outside:
                    outside.add((nx, ny))
                    stack.append((nx, ny))
    all_cells = {(x, y) for y in range(height) for x in range(width)}
    return all_cells - mask - outside


def rect(x0: int, y0: int, x1: int, y1: int) -> set[tuple[int, int]]:
    return {(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}


def lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


# ---------------------------------------------------------------------------
# Plate
# ---------------------------------------------------------------------------
def draw_plate(canvas: Canvas, size: int, margin: int, chamfer: int, bevel: int) -> None:
    layers = [octagon(size, margin + i, chamfer) for i in range(bevel + 2)]
    face = layers[-1]
    x0 = y0 = margin
    x1 = y1 = size - 1 - margin

    for y in range(canvas.height):
        for x in range(canvas.width):
            p = (x, y)
            if p not in layers[0]:
                continue
            if p not in layers[1]:
                canvas.set(x, y, OUTLINE, "outline")
                continue

            # Light bevel along the top/left (and their chamfers); shadow on
            # the bottom/right. Ties go to the highlight, like Win98 chrome.
            dt, dl = y - y0, x - x0
            db, dr = y1 - y, x1 - x
            lit = min(dt, dl) <= min(db, dr)

            if p not in layers[2]:
                canvas.set(x, y, PLATE_HI_1 if lit else PLATE_LO_1, "bevel")
                continue
            if bevel >= 2 and p not in layers[3]:
                canvas.set(x, y, PLATE_HI_2 if lit else PLATE_LO_2, "bevel")
                continue

            t = (y - y0) / max(1, y1 - y0)
            c = (
                lerp(PLATE_FACE_TOP[0], PLATE_FACE_BOTTOM[0], t),
                lerp(PLATE_FACE_TOP[1], PLATE_FACE_BOTTOM[1], t),
                lerp(PLATE_FACE_TOP[2], PLATE_FACE_BOTTOM[2], t),
            )
            canvas.set(x, y, c, "face")


# ---------------------------------------------------------------------------
# Letter masks
# ---------------------------------------------------------------------------
def mask_d(size: int) -> set[tuple[int, int]]:
    m: set[tuple[int, int]] = set()
    if size == 32:
        m |= rect(5, 5, 9, 26)      # stem
        m |= rect(5, 5, 18, 8)      # top bar
        m |= rect(5, 23, 18, 26)    # bottom bar
        m |= rect(17, 8, 19, 8)
        m |= rect(17, 9, 20, 9)
        m |= rect(17, 10, 21, 21)   # rounded right bowl
        m |= rect(17, 22, 20, 22)
        m |= rect(17, 23, 19, 23)
    else:
        m |= rect(3, 3, 4, 12)      # stem
        m |= rect(3, 3, 7, 4)       # top bar
        m |= rect(3, 11, 7, 12)     # bottom bar
        m |= rect(8, 5, 8, 10)      # right bowl
        m |= rect(9, 7, 9, 8)       # bowl bulge
    return m


def mask_s(size: int) -> set[tuple[int, int]]:
    m: set[tuple[int, int]] = set()
    if size == 32:
        m |= rect(20, 17, 28, 18)   # top bar
        m |= rect(20, 19, 21, 21)   # upper left
        m |= rect(20, 22, 28, 23)   # middle bar
        m |= rect(27, 24, 28, 26)   # lower right
        m |= rect(20, 27, 28, 28)   # bottom bar
    else:
        m |= rect(9, 7, 12, 7)      # top bar
        m |= rect(9, 8, 9, 9)       # upper left
        m |= rect(9, 10, 12, 10)    # middle bar
        m |= rect(12, 11, 12, 12)   # lower right
        m |= rect(9, 13, 12, 13)    # bottom bar
    return m


def paint_letter(
    canvas: Canvas,
    mask: set[tuple[int, int]],
    line: RGB,
    main: RGB,
    hi: RGB,
    lo: RGB,
    role: str,
    shade: bool,
    counters: set[tuple[int, int]],
    outline: bool = True,
) -> None:
    if outline:
        edge = dilate(mask) - mask - counters
        for x, y in edge:
            canvas.set(x, y, line, role + "_line")
    for x, y in mask:
        canvas.set(x, y, main, role)
    if not shade:
        return
    for x, y in mask:
        top_left_edge = (x, y - 1) not in mask or (x - 1, y) not in mask
        bottom_right_edge = (x, y + 1) not in mask or (x + 1, y) not in mask
        if top_left_edge:
            canvas.set(x, y, hi, role)
        elif bottom_right_edge:
            canvas.set(x, y, lo, role)


def compose(size: int) -> Canvas:
    canvas = Canvas(size, size)
    margin = 1 if size == 32 else 0
    chamfer = 3 if size == 32 else 2
    bevel = 2 if size == 32 else 1
    draw_plate(canvas, size, margin, chamfer, bevel)

    d = mask_d(size)
    s = mask_s(size)
    d_counters = holes(d, size, size)
    s_counters = holes(s, size, size)

    # Hard drop shadows first, so the letters read as embossed chrome. Never
    # paint through a letter counter (the D bowl must show the plate).
    for x, y in shift(d, 1, 1) - d_counters:
        canvas.set(x, y, DROP_SHADOW, "shadow")
    paint_letter(canvas, d, SILVER_LINE, SILVER, SILVER_HI, SILVER_LO, "silver", True, d_counters)

    for x, y in shift(s, 1, 1) - s_counters:
        canvas.set(x, y, GOLD_SHADOW, "shadow")
    # Where the gold S crosses the silver D, a thin recessed gold line keeps
    # the two metals readable and sells the "threaded through" look.
    d_solid = d | dilate(d)
    for x, y in (dilate(s) - s) & d_solid:
        canvas.set(x, y, GOLD_LINE, "gold_line")
    paint_letter(canvas, s, GOLD_LINE, GOLD, GOLD_HI, GOLD_LO, "gold", (size == 32), s_counters, outline=False)
    return canvas


# ---------------------------------------------------------------------------
# ICO writer / verifier
# ---------------------------------------------------------------------------
def dib_frame(canvas: Canvas) -> bytes:
    w, h = canvas.width, canvas.height
    xor_rows = []
    for y in range(h - 1, -1, -1):
        row = bytearray()
        for x in range(w):
            r, g, b, a = canvas.pixels[y][x]
            row += bytes((b, g, r, a))
        xor_rows.append(bytes(row))
    xor = b"".join(xor_rows)

    stride = ((w + 31) // 32) * 4
    and_rows = []
    for y in range(h - 1, -1, -1):
        row = bytearray(stride)
        for x in range(w):
            if canvas.pixels[y][x][3] == 0:
                row[x // 8] |= 0x80 >> (x % 8)
        and_rows.append(bytes(row))
    and_mask = b"".join(and_rows)

    header = struct.pack(
        "<IiiHHIIiiII",
        40,         # biSize
        w,          # biWidth
        h * 2,      # biHeight: XOR + AND stacked
        1,          # biPlanes
        32,         # biBitCount
        0,          # biCompression = BI_RGB (uncompressed)
        len(xor) + len(and_mask),  # biSizeImage
        0,          # biXPelsPerMeter
        0,          # biYPelsPerMeter
        0,          # biClrUsed
        0,          # biClrImportant
    )
    return header + xor + and_mask


def write_ico(path: Path, canvases: list[Canvas]) -> None:
    frames = [dib_frame(c) for c in canvases]
    header = struct.pack("<HHH", 0, 1, len(frames))
    entries = bytearray()
    offset = 6 + 16 * len(frames)
    for canvas, blob in zip(canvases, frames):
        entries += struct.pack(
            "<BBBBHHII",
            canvas.width if canvas.width < 256 else 0,
            canvas.height if canvas.height < 256 else 0,
            0,   # palette colours
            0,   # reserved
            1,   # planes
            32,  # bpp
            len(blob),
            offset,
        )
        offset += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + b"".join(frames))


def verify_ico(path: Path) -> str:
    data = path.read_bytes()
    if len(data) < 6:
        raise ValueError("ICO too short")
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if (reserved, kind) != (0, 1):
        raise ValueError("bad ICONDIR")
    report = [f"container: ICONDIR reserved=0 type=1 frames={count} bytes={len(data)}"]
    for i in range(count):
        off = 6 + 16 * i
        w, h, colors, res, planes, bpp, size, img_off = struct.unpack_from("<BBBBHHII", data, off)
        if planes != 1 or bpp != 32 or res != 0:
            raise ValueError(f"frame {i}: entry fields invalid")
        if img_off + size > len(data):
            raise ValueError(f"frame {i}: payload out of range")
        bi_size, bi_w, bi_h, bi_planes, bi_bpp, bi_comp, bi_img, _, _, _, _ = struct.unpack_from(
            "<IiiHHIIiiII", data, img_off
        )
        if bi_size != 40:
            raise ValueError(f"frame {i}: BITMAPINFOHEADER size {bi_size} != 40")
        if (bi_w, bi_h, bi_planes, bi_bpp, bi_comp) != (w, h * 2, 1, 32, 0):
            raise ValueError(f"frame {i}: DIB header mismatch")
        xor_len = w * h * 4
        and_stride = ((w + 31) // 32) * 4
        expected = 40 + xor_len + and_stride * h
        if size != expected or bi_img != xor_len + and_stride * h:
            raise ValueError(f"frame {i}: payload size mismatch")
        report.append(
            f"  frame {i}: {w}x{h} XOR={xor_len}B AND={and_stride * h}B "
            f"DIB={size}B biHeight={bi_h} compression=BI_RGB"
        )
    return "\n".join(report)


# ---------------------------------------------------------------------------
# Preview helpers (ASCII + optional PNG for human inspection)
# ---------------------------------------------------------------------------
_ROLE_CHARS = {
    "empty": " ",
    "outline": "#",
    "bevel": "+",
    "face": ".",
    "silver": "D",
    "silver_line": "D",
    "gold": "S",
    "gold_line": "S",
    "shadow": "-",
}


def ascii_preview(canvas: Canvas) -> str:
    lines = []
    for y in range(canvas.height):
        line = "".join(_ROLE_CHARS.get(canvas.roles[y][x], "?") for x in range(canvas.width))
        lines.append(line)
    return "\n".join(lines)


def write_png(path: Path, canvas: Canvas) -> None:
    raw = bytearray()
    for y in range(canvas.height):
        raw.append(0)
        for x in range(canvas.width):
            r, g, b, a = canvas.pixels[y][x]
            raw += bytes((r, g, b, a))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", canvas.width, canvas.height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the Win98 DIB icon for DSH-98.")
    parser.add_argument("--out", default="assets/dsh98.ico", help="output .ico path")
    parser.add_argument("--png", default="", help="optional 32x32 PNG preview path")
    parser.add_argument("--no-preview", action="store_true", help="skip the ASCII preview")
    args = parser.parse_args(argv)

    canvases = [compose(32), compose(16)]
    out = Path(args.out)
    write_ico(out, canvases)
    report = verify_ico(out)
    print(report)

    if args.png:
        write_png(Path(args.png), canvases[0])
        print(f"png preview: {args.png}")

    if not args.no_preview:
        print()
        print("16x16 ASCII preview  (D=silver D, S=gold S, #=outline, +=bevel, .=plate, -=shadow)")
        print(ascii_preview(canvases[1]))

    return 0


if __name__ == "__main__":
    sys.exit(main())
