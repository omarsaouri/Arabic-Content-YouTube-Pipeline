"""Stage 5a — compose the static 4x2 grid from licensed plan assets."""
from __future__ import annotations
import json
import pathlib
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps, features as pil_features

from config import WORK
import formats
import visual_plan
FONT_PATH = "assets/fonts/Cairo.ttf"
FONT_WEIGHT = "Bold"                           # named instance of the Cairo variable font

CANVAS_W, CANVAS_H = 1920, 1080
BG = (18, 18, 24)
BUBBLE_D = 320
COLS, ROWS = 4, 2
# Symmetric centres: 1920 / 4 columns = 480 apart, 80px margin either side.
COL_XS = [1680, 1200, 720, 240]  # first part on the right, as Arabic reads
ROW_YS = [215, 640]                            # leaves the caption band at the bottom free
TITLE_SIZE = 40
TITLE_OFFSET_Y = BUBBLE_D // 2 + 20            # title top edge, below the bubble
TITLE_MAX_W = 440                              # keep labels from colliding with neighbours
RING_WIDTH = 6
RING_COLOR = (245, 245, 245)


def load_font(size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(FONT_PATH, size)
    font.set_variation_by_name(FONT_WEIGHT)
    return font


def circular_bubble(img_path: pathlib.Path, size: int,
                    crop: list[int] | None = None) -> Image.Image:
    source = Image.open(img_path).convert("RGB")
    if crop is not None:
        x, y, w, h = crop
        source = source.crop((x, y, x + w, y + h))
    im = ImageOps.fit(source, (size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size))
    out.paste(im, (0, 0), mask)
    return out


def bubble_center(index: int) -> tuple[int, int]:
    return COL_XS[index % COLS], ROW_YS[index // COLS]


def fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont,
             max_w: int) -> str:
    """Trim an over-long label instead of letting it overlap the next bubble.
    Operates on raw logical Arabic text — trimming from the end removes the
    last-read (visually leftmost) words, which is where an RTL ellipsis belongs."""
    if draw.textlength(text, font=font, direction="rtl") <= max_w:
        return text
    while text and draw.textlength(text + "…", font=font, direction="rtl") > max_w:
        text = text[:-1]
    return text + "…"


def main() -> None:
    script = json.loads((WORK / "script.json").read_text(encoding="utf-8"))
    timeline = json.loads((WORK / "timeline.json").read_text(encoding="utf-8"))
    record = visual_plan.validate(WORK, timeline)
    subs = script["subtopics"]
    if not formats.of(script).grid:
        # Only one format shows the grid. The others keep a plain picture as the spare thumbnail.
        picture = Image.open(WORK / record["grid"]["sub0"]["asset"]).convert("RGB")
        ImageOps.fit(picture, (CANVAS_W, CANVAS_H), Image.LANCZOS).save(WORK / "grid.png")
        print("No grid in this format")
        return
    if len(subs) != COLS * ROWS:
        raise ValueError(f"grid holds exactly {COLS * ROWS} bubbles, script has {len(subs)}")

    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), BG)
    draw = ImageDraw.Draw(canvas)
    title_font = load_font(TITLE_SIZE)

    positions = {}
    for i, sub in enumerate(subs):
        cx, cy = bubble_center(i)
        grid_shot = record["grid"][f"sub{i}"]
        img_path = WORK / grid_shot["asset"]
        if not img_path.exists():
            raise FileNotFoundError(f"missing {img_path} — licensed visual plan required")

        bubble = circular_bubble(img_path, BUBBLE_D, grid_shot["crop"])
        canvas.paste(bubble, (cx - BUBBLE_D // 2, cy - BUBBLE_D // 2), bubble)
        draw.ellipse(
            (cx - BUBBLE_D // 2, cy - BUBBLE_D // 2, cx + BUBBLE_D // 2, cy + BUBBLE_D // 2),
            outline=RING_COLOR, width=RING_WIDTH,
        )

        label = fit_text(draw, sub["bubble_title"], title_font, TITLE_MAX_W)
        draw.text((cx, cy + TITLE_OFFSET_Y), label, font=title_font,
                  fill="white", anchor="ma", direction="rtl")   # middle-ascender: horizontally centred

        positions[i] = {"cx": cx, "cy": cy, "radius": BUBBLE_D // 2}

    canvas.save(WORK / "grid.png")
    (WORK / "bubble_positions.json").write_text(json.dumps(positions, indent=2), encoding="utf-8")
    print(f"Grid built: {WORK}/grid.png ({CANVAS_W}x{CANVAS_H}, {len(subs)} bubbles)")


def _self_check() -> None:
    """ponytail: layout indexing and Arabic shaping are the two things that silently go wrong."""
    assert [bubble_center(i) for i in range(8)] == [
        (240, 215), (720, 215), (1200, 215), (1680, 215),
        (240, 640), (720, 640), (1200, 640), (1680, 640)]
    # every bubble plus its ring fits inside the canvas
    for i in range(8):
        cx, cy = bubble_center(i)
        assert 0 <= cx - BUBBLE_D // 2 and cx + BUBBLE_D // 2 <= CANVAS_W
        assert 0 <= cy - BUBBLE_D // 2 and cy + BUBBLE_D // 2 + TITLE_SIZE <= CANVAS_H

    # Pillow needs libraqm to shape (join) and bidi-reorder Arabic itself — without it,
    # drawing raw Arabic renders as disconnected LTR letters. Reshaping manually here
    # instead would double-shape on top of raqm and garble the text just the same.
    assert pil_features.check("raqm"), "Pillow lacks libraqm — Arabic text cannot render correctly"

    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = load_font(TITLE_SIZE)
    assert fit_text(d, "قصير", font, TITLE_MAX_W) == "قصير"
    assert fit_text(d, "طويل " * 40, font, TITLE_MAX_W).endswith("…")
    trimmed = fit_text(d, "طويل " * 40, font, TITLE_MAX_W)
    assert d.textlength(trimmed, font=font, direction="rtl") <= TITLE_MAX_W
    print("build_grid self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
