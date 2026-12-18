"""Draw the background of the Mac installer window (the .dmg), at 1x and 2x.

    python3 packaging/dmg_background.py OUT_DIR

Layout (in points, the window's content area is exactly W x H, so nothing scrolls):
the U-bear mark and the ursoTTS wordmark at the top, and a coral arrow between the
app icon (left) and the Applications folder (right). build_mac.sh places the two icons
at ICON_Y with their centers at APP_X and APPS_X.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
MARK = ROOT / "docs" / "brand" / "ursotts_mark_360.png"
FONTS = ROOT / "ursotts" / "assets" / "fonts"

W, H = 640, 440                  # content area of the window, in points
APP_X, APPS_X, ICON_Y = 170, 470, 318   # icon centers (build_mac.sh uses the same numbers)
CREAM, INK, CORAL = (246, 239, 230), (27, 27, 27), (217, 119, 87)
MUTED = (120, 108, 98)


def draw(scale: int) -> Image.Image:
    s = scale
    img = Image.new("RGB", (W * s, H * s), CREAM)
    d = ImageDraw.Draw(img)

    # U-bear mark, centered
    mark = Image.open(MARK).convert("RGBA")
    size = 118 * s
    mark = mark.resize((size, size), Image.LANCZOS)
    img.paste(mark, ((W * s - size) // 2, 26 * s), mark)

    # wordmark: "urso" in ink, "TTS" in coral (Poppins Bold)
    f = ImageFont.truetype(str(FONTS / "Poppins-Bold.ttf"), 34 * s)
    a, b = "urso", "TTS"
    wa, wb = d.textlength(a, font=f), d.textlength(b, font=f)
    x = (W * s - (wa + wb)) / 2
    y = 152 * s
    d.text((x, y), a, font=f, fill=INK)
    d.text((x + wa, y), b, font=f, fill=CORAL)

    # one-line hint
    fh = ImageFont.truetype(str(FONTS / "Poppins-Regular.ttf"), 13 * s)
    hint = "Drag ursoTTS into Applications to install"
    d.text(((W * s - d.textlength(hint, font=fh)) / 2, 206 * s), hint, font=fh, fill=MUTED)

    # arrow between the two icons (icons are 112 pt wide)
    x0, x1 = (APP_X + 78) * s, (APPS_X - 78) * s
    cy = ICON_Y * s
    head = 22 * s
    d.rounded_rectangle([x0, cy - 4 * s, x1 - head + 2 * s, cy + 4 * s], radius=4 * s, fill=CORAL)
    d.polygon([(x1, cy), (x1 - head, cy - 16 * s), (x1 - head, cy + 16 * s)], fill=CORAL)
    return img


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    draw(1).save(out / "dmg-bg.png")
    draw(2).save(out / "dmg-bg@2x.png")
    print(f"Wrote {out / 'dmg-bg.png'} and {out / 'dmg-bg@2x.png'} ({W}x{H} pt)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dist")
