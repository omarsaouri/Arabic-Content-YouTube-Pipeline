"""Three thumbnail options per video. Codex paints the scene; code adds the Arabic text.

Option 1 becomes thumbnail.jpg. All three stay in thumbnails/, so the owner can swap in Studio.
This stage is optional: without thumbnail.jpg the bubble grid is used.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile

from PIL import Image, ImageDraw, ImageOps

import formats
from build_grid import load_font
from config import WORK
from models import ask_json, make_images
from prepared_inputs import write_atomic
from scenes import SACRED, open_scene

SIZE = (1280, 720)
OPTIONS = 3
TEXT_W = 560               # text column; the subject keeps the rest
MAX_BYTES = 2_000_000      # YouTube's thumbnail limit
ARABIC_WORD = re.compile(r"[ء-ْ]+[؟!]?")
STYLE = ("cinematic painted illustration, dramatic contrast lighting, saturated colour, "
         "one large subject readable at phone size, clearly an artwork and never a photograph")

PROMPT = """You design YouTube thumbnails for an Arabic history channel.
Give {n} clearly different ideas for the video below.

Rules:
- "scene": English, 15 to 45 words. ONE large subject with strong emotion or contrast, placed
  on the {side} side of the frame, with a plain dark uncluttered area on the other side.
  Accurate to the period. No text, letters, logos, flags or real photographs in the scene.
- Never depict prophets, the Companions or other sacred figures. No gore, no nudity.
- "words": 2 to 4 Modern Standard Arabic words that create strong curiosity. They must be true
  to the script, must not repeat the video title, and carry no diacritics or numerals.

Return only JSON: {{"options": [{{"scene": "...", "words": "..."}}]}}

Script:
{script}
"""


def validate(value: object) -> list[dict]:
    options = value.get("options") if isinstance(value, dict) else None
    if not isinstance(options, list) or len(options) != OPTIONS:
        raise ValueError(f"exactly {OPTIONS} thumbnail options required")
    for option in options:
        if not isinstance(option, dict):
            raise ValueError("malformed thumbnail option")
        scene, words = option.get("scene"), option.get("words")
        if (not isinstance(scene, str) or not 20 <= len(scene) <= 450
                or any(c in scene for c in "\r\n\x00") or SACRED.search(scene)):
            raise ValueError("invalid thumbnail scene")
        if (not isinstance(words, str) or not 2 <= len(words.split()) <= 4
                or not all(ARABIC_WORD.fullmatch(w) for w in words.split())):
            raise ValueError("thumbnail words must be 2 to 4 plain Arabic words")
    return options


def compose(picture: Image.Image, words: str, side: str = "right",
            accent: tuple[int, int, int] = (255, 208, 0)) -> Image.Image:
    """Dark column opposite the subject, the last line in the format's colour."""
    image = ImageOps.fit(picture, SIZE, Image.LANCZOS)
    shade = Image.linear_gradient("L").rotate(-90).resize((TEXT_W + 240, SIZE[1]))
    # Rotated so the mask is opaque at the left edge and clear at the right.
    shade = shade.point(lambda v: int(v * .92))
    left = side == "right"
    image.paste((8, 8, 12), (0 if left else SIZE[0] - shade.width, 0),
                shade if left else ImageOps.mirror(shade))
    centre = 50 + TEXT_W // 2 if left else SIZE[0] - 50 - TEXT_W // 2
    draw = ImageDraw.Draw(image)
    parts = words.split()
    lines = [" ".join(parts[:len(parts) // 2]), " ".join(parts[len(parts) // 2:])]
    size = 190
    while max(draw.textlength(line, font=load_font(size), direction="rtl") for line in lines) > TEXT_W:
        size -= 6
    font = load_font(size)
    for i, line in enumerate(lines):
        y = SIZE[1] // 2 + (i * 2 - 1) * int(size * .62)
        draw.text((centre, y), line, font=font, anchor="mm", direction="rtl",
                  fill=(255, 255, 255) if i == 0 else accent,
                  stroke_width=8, stroke_fill=(0, 0, 0))
    return image


def main() -> None:
    script = json.loads((WORK / "script.json").read_text(encoding="utf-8"))
    fmt = formats.of(script)
    request = PROMPT.format(n=OPTIONS, side=fmt.side, script=json.dumps(
        {"video_title": script["video_title"], "intro": script["intro"],
         "segments": [sub["narration"] for sub in script["subtopics"]]}, ensure_ascii=False))
    try:
        options = validate(ask_json(request))
    except ValueError as exc:
        print(f"Thumbnail ideas rejected once: {exc}", file=sys.stderr)
        options = validate(ask_json(f"{request}\nThe previous answer failed: {exc}\n"))
    folder = WORK / "thumbnails"
    folder.mkdir(exist_ok=True)
    write_atomic(folder / "ideas.json", {"options": options})
    done = []
    with tempfile.TemporaryDirectory() as scratch:
        for i, path in enumerate(make_images([o["scene"] for o in options], STYLE, Path(scratch)), 1):
            picture = open_scene(path) if path else None
            if picture is None:
                continue
            picture.save(folder / f"scene{i}.png")  # lets the words be redone without a new image
            target = folder / f"option{i}.jpg"
            compose(picture, options[i - 1]["words"], fmt.side, fmt.accent).save(target, quality=90)
            if target.stat().st_size > MAX_BYTES:
                raise ValueError("Thumbnail exceeds the YouTube size limit")
            done.append(target)
    if not done:
        raise RuntimeError("No thumbnail image arrived")
    (WORK / "thumbnail.jpg").write_bytes(done[0].read_bytes())
    print(f"Thumbnails ready: {len(done)} of {OPTIONS}")


def _self_check() -> None:
    good = {"options": [{"scene": "A lone sailor on a storm-lit deck", "words": "سفينة لا تغرق"}] * 3}
    assert validate(good)
    for scene, words in (("A lone sailor on a storm-lit deck", "كلمة"),
                         ("A lone sailor on a storm-lit deck", "iron ship"),
                         ("The prophet standing on a mountain", "سفينة لا تغرق")):
        try:
            validate({"options": [{"scene": scene, "words": words}] * 3})
        except ValueError:
            continue
        raise AssertionError((scene, words))
    image = compose(Image.new("RGB", (1664, 936), (120, 90, 60)), "سفينة لا تغرق أبدا")
    assert image.size == SIZE
    assert max(image.getpixel((5, 5))) < 40 and image.getpixel((1270, 5)) == (120, 90, 60)
    mirrored = compose(Image.new("RGB", (1664, 936), (120, 90, 60)), "سفينة لا تغرق أبدا", "left")
    assert mirrored.getpixel((5, 5)) == (120, 90, 60) and max(mirrored.getpixel((1270, 5))) < 40
    print("thumbnail self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
