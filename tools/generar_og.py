"""Genera web/assets/img/og.png (1200x630) sin dependencias: fondo oscuro, anillo y tijeras cobre.

Uso: python tools/generar_og.py
"""
import math
import struct
import zlib
from pathlib import Path

W, H = 1200, 630
OUT = Path(__file__).resolve().parent.parent / "web" / "assets" / "img" / "og.png"
COPPER = (217, 146, 91)
BG1, BG2 = (22, 18, 15), (43, 33, 26)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def pixel(x, y):
    t = min(1.0, (x / W) * 0.6 + (y / H) * 0.4)
    c = lerp(BG1, BG2, t)
    cx, cy = 600, 300
    d = math.hypot(x - cx, y - cy)
    s = 1.6  # escala del logo
    if abs(d - 150) < 9:
        return COPPER
    # tijeras (mismo dibujo que logo.svg, centrado)
    lx, ly = (x - cx) / s + 32, (y - cy) / s + 32
    for ox in (22, 42):
        if abs(math.hypot(lx - ox, ly - 42) - 6) < 2.2:
            return COPPER
    if seg_dist(lx, ly, 26, 37, 44, 16) < 2.2 or seg_dist(lx, ly, 38, 37, 20, 16) < 2.2:
        return COPPER
    if 560 <= y <= 570 and 450 <= x <= 750:
        return COPPER
    return c


def main():
    raw = bytearray()
    for y in range(H):
        raw.append(0)
        for x in range(W):
            raw.extend(pixel(x, y))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    OUT.write_bytes(png)
    print(f"{OUT} ({len(png)} bytes)")


if __name__ == "__main__":
    main()
