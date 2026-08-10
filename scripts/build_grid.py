import json, pathlib
from PIL import Image, ImageDraw, ImageFont, ImageOps

WORK = pathlib.Path("work")
IMG_DIR = WORK / "images"
FONT_PATH = "assets/fonts/Cairo-Bold.ttf"

CANVAS_W, CANVAS_H = 1920, 1080
BUBBLE_D = 320
COLS, ROWS = 4, 2
COL_XS = [280, 760, 1240, 1720 - 40]          # bubble centers, x
ROW_YS = [300, 760]                            # bubble centers, y
TITLE_OFFSET_Y = BUBBLE_D // 2 + 20            # title baseline below bubble center

def circular_bubble(img_path: pathlib.Path, size: int) -> Image.Image:
    im = Image.open(img_path).convert("RGB")
    im = ImageOps.fit(im, (size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size))
    out.paste(im, (0, 0), mask)
    return out

def bubble_center(index: int) -> tuple[int, int]:
    col = index % COLS
    row = index // COLS
    return COL_XS[col], ROW_YS[row]

def main():
    script = json.loads((WORK / "script.json").read_text())
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), (18, 18, 24))  # dark background
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.truetype(FONT_PATH, 40)

    positions = {}
    for i, sub in enumerate(script["subtopics"]):
        cx, cy = bubble_center(i)
        bubble = circular_bubble(IMG_DIR / f"bubble_{i}.jpg", BUBBLE_D)
        canvas.paste(bubble, (cx - BUBBLE_D // 2, cy - BUBBLE_D // 2), bubble)

        text = sub["bubble_title"]
        bbox = draw.textbbox((0, 0), text, font=title_font)
        tw = bbox[2] - bbox[0]
        draw.text((cx - tw / 2, cy + TITLE_OFFSET_Y), text, font=title_font, fill="white")

        positions[i] = {"cx": cx, "cy": cy, "radius": BUBBLE_D // 2}

    canvas.save(WORK / "grid.png")
    (WORK / "bubble_positions.json").write_text(json.dumps(positions, indent=2))
    print("Grid built: work/grid.png")

if __name__ == "__main__":
    main()
