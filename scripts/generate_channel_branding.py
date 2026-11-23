"""One-time human step — generates channel branding assets (avatar, banner, About
description, keywords, mid-video subscribe/like reminder badge) for "أرض الحكايات"
into branding/. Not part of run_pipeline.sh: these are channel-level assets set once
(via YouTube Studio, or reused daily as a static overlay), not per-video output.

Uses Pollinations.ai (free, keyless — same service fetch_images.py falls back to) for
the artwork, then overlays Arabic text on top with Pillow/libraqm, the same reliable
approach build_grid.py uses for bubble titles.
"""
import pathlib
import sys
import urllib.parse
from io import BytesIO

import requests
import truststore
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from config import CHANNEL_NAME
from fetch_images import pollinations_wait

truststore.inject_into_ssl()

OUT_DIR = pathlib.Path("branding")
FONT_PATH = "assets/fonts/Cairo.ttf"
UA = {"User-Agent": "arabic-content-pipeline/1.0 (personal YouTube automation)"}
ATTEMPTS = 3

AVATAR_SIZE = 800   # YouTube profile picture: square, recommended 800x800
BANNER_W, BANNER_H = 2560, 1440          # YouTube channel art canvas
SAFE_W, SAFE_H = 1546, 423               # centered region visible on every device

TAGLINE = "حكايات من الوطن العربي"

# Mid-video subscribe/like reminder badge — composited by build_zoom_clips.py onto
# subtopic #4 (sub3) of every video. Generated once here, reused daily as a static
# overlay so the pipeline never depends on a network call to show it.
REMINDER_TEXT = "اشترك واضغط لايك"
REMINDER_W, REMINDER_H = 640, 150

AVATAR_PROMPT = (
    "flat design app icon, dribbble icon design, simple crescent moon and three sand "
    "dune waves silhouette, solid flat dark navy blue circle background, single flat "
    "amber gold color shape, 2D vector illustration, no gradient, no shadow, no 3D, no "
    "texture, no text, no letters, no people, perfectly centered, symmetrical, minimal "
    "flat icon"
)
AVATAR_SEED = 3   # picked after comparing several seeds — best centering + palette match
BANNER_PROMPT = (
    "wide cinematic panorama, silhouette of an ancient Arab city skyline with domes and "
    "minarets against a warm golden desert dusk sky, sand dunes in foreground, moody "
    "atmospheric lighting, sepia and amber tones fading to dark navy at the edges, calm "
    "empty sky in the center, no text, no letters, no words, no people, cinematic wide shot"
)

DESCRIPTION = (
    "أرض الحكايات هو رحلة يومية إلى زوايا منسية من تاريخ وثقافة واقتصاد الوطن العربي — "
    "حكايات حقيقية، غريبة أحياناً ومدهشة دائماً، لم تسمع بها من قبل.\n\n"
    "من مدن اندثرت إلى صناعات تلاشت، ومن أحداث غيّرت مصير بلد بأكمله إلى شخصيات صنعت "
    "التاريخ في صمت. كل حلقة قصيرة، مبنية على بحث دقيق، تأخذك إلى بلد عربي مختلف لتكتشف "
    "معه قصة واحدة تستحق أن تُروى.\n\n"
    "اشترك لتصلك حكاية جديدة كل يوم."
)
KEYWORDS = [
    "قصص", "تاريخ", "الوطن العربي", "تراث", "حكايات", "تاريخ عربي", "ثقافة عربية",
    "وثائقي قصير", "تاريخ منسي", "اقتصاد", "عالم عربي",
    "Arab history", "Arab world", "Arabic stories", "MENA history",
    "hidden history", "short documentary",
]


def gen_pollinations(prompt: str, width: int, height: int, seed: int) -> Image.Image:
    """Raises if it cannot produce a usable image — no silent placeholder fallback."""
    url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
           f"?width={width}&height={height}&seed={seed}&nologo=true")
    for attempt in range(1, ATTEMPTS + 1):
        pollinations_wait()
        try:
            r = requests.get(url, headers=UA, timeout=180)
            r.raise_for_status()
            Image.open(BytesIO(r.content)).verify()
            return Image.open(BytesIO(r.content)).convert("RGB")
        except (requests.RequestException, UnidentifiedImageError, OSError) as exc:
            print(f"  pollinations failed (attempt {attempt}/{ATTEMPTS}): "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
    raise RuntimeError(f"could not generate an image for prompt: {prompt[:60]}...")


def load_font(size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(FONT_PATH, size)
    font.set_variation_by_name("Bold")
    return font


def build_banner(bg: Image.Image) -> Image.Image:
    """Darken the safe-area band first so the overlaid title is legible regardless of
    what the generated artwork looks like there — don't rely on the prompt for contrast."""
    canvas = bg.resize((BANNER_W, BANNER_H), Image.LANCZOS).convert("RGBA")
    safe_x0 = (BANNER_W - SAFE_W) // 2
    safe_y0 = (BANNER_H - SAFE_H) // 2

    shade = Image.new("RGBA", (BANNER_W, BANNER_H), (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle(
        (0, safe_y0 - 40, BANNER_W, safe_y0 + SAFE_H + 40), fill=(12, 12, 16, 165))
    canvas = Image.alpha_composite(canvas, shade)

    draw = ImageDraw.Draw(canvas)
    cx, cy = BANNER_W // 2, BANNER_H // 2
    title_font = load_font(120)
    tagline_font = load_font(46)
    draw.text((cx, cy - 20), CHANNEL_NAME, font=title_font, fill="white",
              anchor="mm", direction="rtl", stroke_width=3, stroke_fill=(12, 12, 16))
    draw.text((cx, cy + 90), TAGLINE, font=tagline_font, fill=(255, 215, 0),
              anchor="mm", direction="rtl", stroke_width=2, stroke_fill=(12, 12, 16))
    return canvas.convert("RGB")


def build_reminder_overlay() -> Image.Image:
    """Small rounded badge, transparent background, for ffmpeg to overlay on top of a
    video clip — pure Pillow, no Pollinations call needed for a plain text badge."""
    canvas = Image.new("RGBA", (REMINDER_W, REMINDER_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, REMINDER_W, REMINDER_H), radius=28, fill=(12, 12, 16, 210))
    font = load_font(52)
    draw.text((REMINDER_W // 2, REMINDER_H // 2), REMINDER_TEXT, font=font,
              fill=(255, 215, 0), anchor="mm", direction="rtl",
              stroke_width=2, stroke_fill=(12, 12, 16))
    return canvas


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print("Generating avatar...")
    avatar = gen_pollinations(AVATAR_PROMPT, 768, 768, seed=AVATAR_SEED)
    avatar = avatar.resize((AVATAR_SIZE, AVATAR_SIZE), Image.LANCZOS)
    avatar.save(OUT_DIR / "avatar.png")

    print("Generating banner background...")
    bg = gen_pollinations(BANNER_PROMPT, 1280, 720, seed=43)   # generate small, upscale
    banner = build_banner(bg)
    banner.save(OUT_DIR / "banner.png")

    (OUT_DIR / "description.txt").write_text(DESCRIPTION, encoding="utf-8")
    (OUT_DIR / "keywords.txt").write_text(", ".join(KEYWORDS), encoding="utf-8")

    print("Generating reminder overlay badge...")
    reminder = build_reminder_overlay()
    reminder.save(OUT_DIR / "reminder_overlay.png")

    print(f"Done: {OUT_DIR}/avatar.png ({avatar.size[0]}x{avatar.size[1]}), "
          f"{OUT_DIR}/banner.png ({banner.size[0]}x{banner.size[1]}), "
          f"{OUT_DIR}/reminder_overlay.png ({reminder.size[0]}x{reminder.size[1]}), "
          f"description.txt, keywords.txt")


if __name__ == "__main__":
    main()
