#!/usr/bin/env python3
"""Generate the PWA icons (charcoal/green SellWithMI style).

The PNG icons are not stored in git (binary files); run this once after
cloning, before building the frontend:

    pip install Pillow
    python scripts/generate_icons.py

Writes frontend/public/icons/{icon-192,icon-512,maskable-512,apple-touch-icon}.png
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CHARCOAL = (46, 46, 46)      # #2E2E2E
GREEN = (0, 177, 79)         # #00B14F
MINT = (227, 250, 245)       # #E3FAF5
OUT = Path(__file__).resolve().parent.parent / "frontend" / "public" / "icons"


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default(size=size)


def make_icon(size: int, maskable: bool = False) -> Image.Image:
    img = Image.new("RGB", (size, size), CHARCOAL)
    draw = ImageDraw.Draw(img)
    # Maskable icons need the artwork inside the central safe zone (~80%).
    pad = int(size * (0.20 if maskable else 0.10))
    box = [pad, pad, size - pad, size - pad]
    draw.rounded_rectangle(box, radius=int(size * 0.18), fill=GREEN)
    letter = "S"
    font = _font(int(size * (0.42 if maskable else 0.52)))
    bbox = draw.textbbox((0, 0), letter, font=font)
    x = (size - (bbox[2] - bbox[0])) / 2 - bbox[0]
    y = (size - (bbox[3] - bbox[1])) / 2 - bbox[1]
    draw.text((x, y), letter, font=font, fill=MINT)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = {
        "icon-192.png": make_icon(192),
        "icon-512.png": make_icon(512),
        "maskable-512.png": make_icon(512, maskable=True),
        "apple-touch-icon.png": make_icon(180),
    }
    for name, img in targets.items():
        path = OUT / name
        img.save(path, "PNG")
        print(f"wrote {path} ({img.width}x{img.height})")


if __name__ == "__main__":
    main()
