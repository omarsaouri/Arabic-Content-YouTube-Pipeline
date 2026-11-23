"""Stage 5c — .ass captions: the whole chunk sits static on screen, and a single
amber highlight jumps from word to word (right-to-left) in sync with narration."""
import json
import pathlib
import subprocess
import sys

from PIL import Image, ImageFont

WORK = pathlib.Path("work")
WORDS_PER_LINE = 10
MAX_LINE_GAP = 0.8       # seconds of silence that force a new caption line

# The intro clip is the opening static grid shot — the same frame upload_youtube.py
# sets as the explicit custom thumbnail. Keeping it caption-free means the thumbnail
# and the video's first seconds both show the clean grid, no burned-in text over it.
NO_CAPTION_KEYS = {"intro"}

CPS_REFERENCE = 20.0    # Szarkowska & Gerber-Morón (PLOS ONE): 20 cps tested clean,
                         # no comprehension penalty — a spot-check reference, not a gate

FONT_PATH = "assets/fonts/Cairo.ttf"
FONTS_DIR = "assets/fonts"
FONT_WEIGHT = "Bold"     # matches the Style's Bold=-1 flag — must match for width math
FONT_SIZE = 72           # matches the Style's Fontsize field
PLAY_RES_W, PLAY_RES_H = 1920, 1080
MARGIN_L, MARGIN_R = 60, 60
CLIP_PAD = 8             # px each clip window is widened by, so a word's outline/shadow
                          # isn't cut off at its own boundary
CALIBRATION_TEXT = "في قلب اليمن تختبئ مدينة كانت يومًا عاصمة"

# libass re-shapes text into a fresh run at every inline style override, and does not
# re-run bidi across those run boundaries — an untagged multi-word run next to a \c
# override renders with its words in raw typed order instead of right-to-left
# (confirmed empirically; holds regardless of where the tag sits in the string). \c
# is therefore unusable for per-word colour inside one Dialogue line. Instead: one
# static plain-text base line per chunk (Style "Caption", no inline tags at all, so
# bidi is untouched) plus one amber plain-text duplicate per word (Style "Highlight",
# same text, same tagless run) restricted to that word's on-screen rectangle with
# \clip — color comes from the Style column, never from text-embedded overrides.
ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Cairo,72,&H00FFFFFF,&H00FFFFFF,&H00202020,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,90,1
Style: Highlight,Cairo,72,&H0000D7FF,&H0000D7FF,&H00202020,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_font: ImageFont.FreeTypeFont | None = None
_libass_scale: float | None = None


def _load_font() -> ImageFont.FreeTypeFont:
    global _font
    if _font is None:
        _font = ImageFont.truetype(FONT_PATH, FONT_SIZE)
        _font.set_variation_by_name(FONT_WEIGHT)
    return _font


def libass_scale() -> float:
    """Pillow (FreeType direct) and libass (fontconfig + HarfBuzz) disagree on how
    many pixels 'Fontsize: 72' actually renders to for this font — confirmed
    empirically at ~0.48-0.495x, consistently, regardless of the text sampled.
    Rather than hardcode that ratio (a font update, libass build, or fontconfig
    match could all shift it), measure it fresh once per run against a real render."""
    global _libass_scale
    if _libass_scale is not None:
        return _libass_scale

    calib_dir = WORK / "_caption_calib"    # relative: ffmpeg's ass filter needs a
    calib_dir.mkdir(parents=True, exist_ok=True)   # relative fontsdir/ass path
    ass_path, png_path = calib_dir / "calib.ass", calib_dir / "calib.png"
    line = (f"Dialogue: 0,0:00:00.00,0:00:02.00,Caption,,0,0,0,,"
            r"{\q2}" + CALIBRATION_TEXT)
    ass_path.write_text(ASS_HEADER + line + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=black:s={PLAY_RES_W}x{PLAY_RES_H}",
         "-vf", f"ass={ass_path.as_posix()}:fontsdir={FONTS_DIR}",
         "-update", "1", "-frames:v", "1", str(png_path)],
        capture_output=True, text=True, check=True,
    )
    frame = Image.open(png_path).convert("L")
    bbox = frame.point(lambda b: 255 if b > 60 else 0).getbbox()
    for leftover in calib_dir.iterdir():
        leftover.unlink()
    calib_dir.rmdir()
    if not bbox:
        raise RuntimeError("libass calibration render produced no visible text")

    predicted_w = _load_font().getlength(CALIBRATION_TEXT, direction="rtl")
    _libass_scale = (bbox[2] - bbox[0]) / predicted_w
    return _libass_scale


def fmt_time(t: float) -> str:
    """ASS timestamps are H:MM:SS.cc — hours unpadded, centiseconds."""
    t = max(t, 0.0)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def group_words(all_words: list[dict]) -> list[list[dict]]:
    """Chunk into short on-screen lines, breaking early on a pause so one line never
    spans the silence between two narration segments."""
    lines: list[list[dict]] = []
    chunk: list[dict] = []
    for w in all_words:
        if chunk and (len(chunk) >= WORDS_PER_LINE
                      or w["start"] - chunk[-1]["end"] > MAX_LINE_GAP):
            lines.append(chunk)
            chunk = []
        chunk.append(w)
    if chunk:
        lines.append(chunk)
    return lines


def word_clip_boxes(texts: list[str]) -> list[tuple[float, float, float, float]]:
    """Pixel (x1,y1,x2,y2) clip rectangle for each word, in chunk/spoken order.

    Bidi lays the joined line out right-to-left, so word 0 (spoken first) sits at the
    line's right edge — computed the same way a plain (tagless, correctly-shaped)
    render would lay it out, by measuring cumulative prefix widths."""
    font = _load_font()
    scale = libass_scale()

    def width(s: str) -> float:
        return font.getlength(s, direction="rtl") * scale if s else 0.0

    prefix = [0.0]
    for k in range(1, len(texts) + 1):
        prefix.append(width(" ".join(texts[:k])))
    total = prefix[-1]

    center_x = MARGIN_L + (PLAY_RES_W - MARGIN_L - MARGIN_R) / 2
    right_edge = center_x + total / 2

    boxes = []
    for i in range(len(texts)):
        x_right = right_edge - prefix[i] + CLIP_PAD
        x_left = right_edge - prefix[i + 1] - CLIP_PAD
        boxes.append((x_left, 0.0, x_right, float(PLAY_RES_H)))
    return boxes


def dialogue_lines(chunk: list[dict]) -> list[str]:
    """Layer 0: one static plain-text event for the whole chunk. Layer 1: one amber
    duplicate per word, clipped to that word's box, so exactly one word is ever lit."""
    texts = [w["text"] for w in chunk]
    plain = " ".join(texts)
    start, end = chunk[0]["start"], chunk[-1]["end"]
    lines = [f"Dialogue: 0,{fmt_time(start)},{fmt_time(end)},Caption,,0,0,0,,"
             r"{\q2}" + plain]

    boxes = word_clip_boxes(texts)
    for i, w in enumerate(chunk):
        seg_end = chunk[i + 1]["start"] if i + 1 < len(chunk) else chunk[-1]["end"]
        x1, y1, x2, y2 = boxes[i]
        clip = f"{{\\q2\\clip({x1:.1f},{y1:.1f},{x2:.1f},{y2:.1f})}}"
        lines.append(f"Dialogue: 1,{fmt_time(w['start'])},{fmt_time(seg_end)},"
                     f"Highlight,,0,0,0,,{clip}{plain}")
    return lines


def build_lines(all_words: list[dict]) -> list[str]:
    lines: list[str] = []
    for chunk in group_words(all_words):
        lines.extend(dialogue_lines(chunk))
    return lines


def chunk_cps(chunk: list[dict]) -> float:
    """Characters-per-second for one caption chunk's displayed text — a diagnostic
    number for the stage-7 spot-check, not a gate (see docs/improvement-plan.md §7:
    20 cps tested clean in the eye-tracking research, it's not a ceiling to avoid)."""
    duration = chunk[-1]["end"] - chunk[0]["start"]
    if duration <= 0:
        return 0.0
    plain = " ".join(w["text"] for w in chunk)
    return len(plain) / duration


def main() -> None:
    timeline = json.loads((WORK / "timeline.json").read_text(encoding="utf-8"))
    all_words = [w for entry in timeline if entry["key"] not in NO_CAPTION_KEYS
                 for w in entry["words"]]
    if not all_words:
        raise ValueError("timeline.json has no word timestamps — captions would be empty")

    chunks = group_words(all_words)
    lines = [line for chunk in chunks for line in dialogue_lines(chunk)]
    (WORK / "captions.ass").write_text(ASS_HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    print(f"Captions built: {len(all_words)} words across {len(lines)} events, "
          f"last word ends at {all_words[-1]['end']:.1f}s")

    cps_values = [chunk_cps(c) for c in chunks]
    over_floor = sum(1 for v in cps_values if v > CPS_REFERENCE)
    print(f"cps diagnostic: avg={sum(cps_values) / len(cps_values):.1f}, "
          f"max={max(cps_values):.1f}, {over_floor}/{len(chunks)} chunks exceed "
          f"{CPS_REFERENCE:.0f} cps (for spot-check reference, not a failure — "
          f"20 cps tested clean in the eye-tracking research)")


def _self_check() -> None:
    """ponytail: verifies the base line is static (unchanged across the chunk) and
    that per-word clip boxes butt up against each other right-to-left with no gap."""
    assert fmt_time(0) == "0:00:00.00"
    assert fmt_time(3671.5) == "1:01:11.50"

    words = [{"text": f"w{i}", "start": i * 1.0, "end": i * 1.0 + 0.6} for i in range(22)]
    assert [len(c) for c in group_words(words)] == [10, 10, 2]

    # a long pause breaks the line early rather than spanning the silence
    paused = [{"text": "a", "start": 0.0, "end": 0.5}, {"text": "b", "start": 3.0, "end": 3.4}]
    assert [len(c) for c in group_words(paused)] == [1, 1]

    # the opening grid shot (intro) stays caption-free — same filter main() applies
    fake_timeline = [
        {"key": "intro", "words": [{"text": "x", "start": 0.0, "end": 0.5}]},
        {"key": "sub0", "words": [{"text": "y", "start": 1.0, "end": 1.5}]},
    ]
    filtered = [w for entry in fake_timeline if entry["key"] not in NO_CAPTION_KEYS
                for w in entry["words"]]
    assert filtered == [{"text": "y", "start": 1.0, "end": 1.5}], "intro words leaked into captions"

    chunk = [{"text": "a", "start": 10.0, "end": 10.4},
             {"text": "b", "start": 10.9, "end": 11.5}]
    lines = dialogue_lines(chunk)
    assert len(lines) == 3, "one static base line + one highlight event per word"

    assert lines[0].startswith("Dialogue: 0,0:00:10.00,0:00:11.50,Caption") and "\\c&H" not in lines[0]
    assert lines[1].startswith("Dialogue: 1,0:00:10.00,0:00:10.90,Highlight")
    assert lines[2].startswith("Dialogue: 1,0:00:10.90,0:00:11.50,Highlight")
    assert "\\c&H" not in lines[1] and "\\c&H" not in lines[2], "colour must come from Style, not inline"
    assert lines[1].endswith("a b") and lines[2].endswith("a b"), "text is identical, unclipped"

    # word 0 ("a", spoken first) sits at the line's right edge; word 1 ("b") is to its
    # left, and their clip boxes meet with no gap between them once the pad cancels out
    boxes = word_clip_boxes(["a", "b"])
    x1_a, _, x2_a, _ = boxes[0]
    x1_b, _, x2_b, _ = boxes[1]
    assert x2_a > x2_b and x1_a > x1_b, "word 0 must sit to the right of word 1"
    assert abs((x1_a + CLIP_PAD) - (x2_b - CLIP_PAD)) < 0.01, "boxes must share a boundary"

    # cps = displayed chars / duration; "ab cd" is 5 chars over 2.5s
    cps_chunk = [{"text": "ab", "start": 0.0, "end": 1.0}, {"text": "cd", "start": 1.0, "end": 2.5}]
    assert abs(chunk_cps(cps_chunk) - 5 / 2.5) < 1e-9
    zero_duration = [{"text": "a", "start": 1.0, "end": 1.0}]
    assert chunk_cps(zero_duration) == 0.0, "zero duration must not raise ZeroDivisionError"
    print("build_captions self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
