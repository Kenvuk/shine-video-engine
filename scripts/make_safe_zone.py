#!/usr/bin/env python3
"""Generate assets/safe-zone-reference.png — a 1080x1920 diagram of the TikTok /
Instagram Reels / YouTube Shorts UI safe zones (the regions covered by apps' overlays).

Numbers are the commonly cited 9:16 safe-area guides (2026): keep text/logos inside the
centre column: top ~250 px, bottom ~480 px and right ~180 px are overlapped by UI.
They are guidance, not a platform contract — verify on the live app when it matters.
"""
from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
TOP, BOTTOM, RIGHT = 250, 480, 180
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def font(size: int):
    for f in FONT_CANDIDATES:
        if pathlib.Path(f).exists():
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                pass
    return ImageFont.load_default()


def main() -> int:
    out = pathlib.Path(__file__).resolve().parents[1] / "assets" / "safe-zone-reference.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (W, H), (14, 12, 10))
    d = ImageDraw.Draw(img, "RGBA")

    # safe area
    safe = (0, TOP, W - RIGHT, H - BOTTOM)
    d.rectangle(safe, fill=(255, 200, 61, 42), outline=(255, 200, 61, 230), width=6)
    # blocked zones
    d.rectangle((0, 0, W, TOP), fill=(255, 60, 40, 70), outline=(255, 90, 70, 220), width=4)
    d.rectangle((0, H - BOTTOM, W, H), fill=(255, 60, 40, 70), outline=(255, 90, 70, 220), width=4)
    d.rectangle((W - RIGHT, 0, W, H), fill=(255, 60, 40, 46), outline=(255, 90, 70, 220), width=4)

    f_title = font(64)
    f_sub = font(36)
    f_big = font(46)

    d.text((60, TOP + 40), "SAFE AREA — 1080×1920 (9:16)", font=f_title, fill=(255, 240, 200))
    d.text((60, TOP + 130), "Keep captions, logos and key text inside this box.", font=f_sub, fill=(255, 232, 190))
    d.text((60, TOP + 200), "TikTok · Reels · Shorts UI overlays:", font=f_sub, fill=(255, 232, 190))
    d.text((60, TOP + 260), f"• top {TOP}px — status bar / tabs", font=f_sub, fill=(255, 232, 190))
    d.text((60, TOP + 320), f"• bottom {BOTTOM}px — caption, username, CTA", font=f_sub, fill=(255, 232, 190))
    d.text((60, TOP + 380), f"• right {RIGHT}px — like / comment / share rail", font=f_sub, fill=(255, 232, 190))
    d.text((60, TOP + 480), "Caption baseline in SHINE shorts ≈ y 1260", font=f_sub, fill=(255, 232, 190))

    d.text((40, TOP // 2 - 28), "TOP UI ZONE 250px", font=f_big, fill=(255, 210, 200))
    d.text((40, H - BOTTOM + 190), "BOTTOM UI ZONE 480px", font=f_big, fill=(255, 210, 200))
    d.multiline_text((W - RIGHT + 14, 760), "RIGHT\nRAIL\n180px", font=f_sub, fill=(255, 210, 200), spacing=8)

    img.save(out)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
