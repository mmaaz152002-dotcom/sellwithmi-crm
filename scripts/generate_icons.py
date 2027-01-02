#!/usr/bin/env python3
"""Generate the PWA/favicon icons from the SellWithMI company mark.

The mark (green "M": two pillars + inverted triangle, white arch caps,
eyes + smile) is drawn geometrically, matching
frontend/src/components/Logo.tsx and public/favicon.svg, so no binary
logo asset is needed in git. PNG icons are not stored in git; run once
after cloning (the frontend Docker build runs this automatically):

    pip install Pillow
    python scripts/generate_icons.py          # repo root copy
    python frontend/scripts/generate_icons.py # frontend copy (Docker)

Writes frontend/public/icons/{icon-192,icon-512,maskable-512,
apple-touch-icon,favicon-32,favicon-16}.png
"""
from pathlib import Path

from PIL import Image, ImageDraw

CHARCOAL = (46, 46, 46)      # #2E2E2E
GREEN = (0, 177, 79)         # #00B14F
WHITE = (255, 255, 255)
OUT = Path(__file__).resolve().parent.parent / "frontend" / "public" / "icons"
SS = 4  # supersampling for clean edges


def _mark(draw: ImageDraw.ImageDraw, ox: float, oy: float, s: float) -> None:
    """Draw the M mark in a 100x72 box scaled by s at offset (ox, oy)."""
    def X(v: float) -> float: return ox + v * s
    def Y(v: float) -> float: return oy + v * s
    # arch caps above the pillars
    for x0 in (0, 78):
        draw.pieslice([X(x0), Y(19), X(x0 + 22), Y(41)], 180, 360, fill=WHITE)
    # pillars
    draw.rectangle([X(0), Y(28), X(22), Y(72)], fill=GREEN)
    draw.rectangle([X(78), Y(28), X(100), Y(72)], fill=GREEN)
    # inverted triangle
    draw.polygon([(X(6), Y(2)), (X(94), Y(2)), (X(50), Y(52))], fill=GREEN)
    # face
    for cx in (35, 65):
        r = 4.6 * s
        draw.ellipse([X(cx) - r, Y(58) - r, X(cx) + r, Y(58) + r], fill=WHITE)
    draw.arc([X(39), Y(56), X(61), Y(74)], 15, 165,
             fill=WHITE, width=max(1, round(3.6 * s)))


def make_icon(size: int, maskable: bool = False) -> Image.Image:
    big = size * SS
    img = Image.new("RGB", (big, big), CHARCOAL)
    draw = ImageDraw.Draw(img)
    # Mark occupies the central zone; maskable keeps the ~80% safe area.
    frac = 0.62 if maskable else 0.72
    w = big * frac
    s = w / 100
    _mark(draw, (big - w) / 2, (big - 72 * s) / 2, s)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = {
        "icon-192.png": make_icon(192),
        "icon-512.png": make_icon(512),
        "maskable-512.png": make_icon(512, maskable=True),
        "apple-touch-icon.png": make_icon(180),
        "favicon-32.png": make_icon(32),
        "favicon-16.png": make_icon(16),
    }
    for name, img in targets.items():
        path = OUT / name
        img.save(path, "PNG")
        print(f"wrote {path} ({img.width}x{img.height})")


if __name__ == "__main__":
    main()
