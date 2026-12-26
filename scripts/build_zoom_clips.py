"""Stage 5b — licensed word-timed shots with grid zoom transitions."""
from __future__ import annotations
import json
import pathlib
import subprocess
import sys

from PIL import Image, ImageDraw, features as pil_features

from config import WORK
import visual_plan
CLIPS_DIR = WORK / "clips"

FPS = 30
CANVAS_W, CANVAS_H = 1920, 1080
MAX_ZOOM = 1.9
EASE_FRAMES = 20   # ~0.67s ease in/out at 30fps
ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]

# Mid-video subscribe/like reminder — a brief top-right badge composited onto subtopic
# #4's clip (sub3, 4th of 8), generated once by generate_channel_branding.py and reused
# daily as a static overlay.
GRID_HOLD = 3.0        # seconds of chapter grid that close the intro
REMINDER_KEY = "sub3"
REMINDER_PATH = pathlib.Path("branding/reminder_overlay.png")
REMINDER_DELAY = 2.0    # seconds into the clip before the badge starts fading in
REMINDER_HOLD = 3.0     # seconds fully visible
REMINDER_FADE = 0.4     # seconds each of fade-in and fade-out
REMINDER_MARGIN = 40    # px from the top/right edge


def zoompan_expr(cx: int, cy: int, n_frames: int) -> tuple[str, str, str]:
    """(zoom, x, y) expressions for a zoompan that eases in to a close-up centred on
    (cx, cy), holds, then eases back out.

    x/y are clamped to the source bounds: a bubble near an edge would otherwise ask for
    a crop window starting off-canvas, and the framing would silently shift instead.
    """
    hold_end = n_frames - EASE_FRAMES
    zoom = (
        f"if(lte(on,{EASE_FRAMES}),1+({MAX_ZOOM}-1)*on/{EASE_FRAMES},"
        f"if(lte(on,{hold_end}),{MAX_ZOOM},"
        f"max(1,{MAX_ZOOM}-({MAX_ZOOM}-1)*(on-{hold_end})/{EASE_FRAMES})))"
    )
    # Keep the target point centred under the crop window at the current zoom.
    x = f"max(0,min({cx}-(iw/zoom/2),iw-iw/zoom))"
    y = f"max(0,min({cy}-(ih/zoom/2),ih-ih/zoom))"
    return zoom, x, y


def frame_pos(cx: int, cy: int, zoom: float = MAX_ZOOM) -> tuple[int, int]:
    """Where a source point lands in the output frame at the given zoom.

    The outer columns sit 240px from the canvas edge while a 1.9x crop is 1010px
    wide, so their crop window clamps at the border and the bubble is framed
    off-centre by design — this returns where it actually ends up.
    """
    crop_w, crop_h = CANVAS_W / zoom, CANVAS_H / zoom
    x0 = max(0.0, min(cx - crop_w / 2, CANVAS_W - crop_w))
    y0 = max(0.0, min(cy - crop_h / 2, CANVAS_H - crop_h))
    return round((cx - x0) * zoom), round((cy - y0) * zoom)


def _run(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}):\n{proc.stderr[-2000:]}")


def assert_clip_frames(path: pathlib.Path, expected: int) -> None:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "default=nokey=1:noprint_wrappers=1",
         str(path)], capture_output=True, text=True, check=True)
    try:
        actual = int(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"Could not count frames in {path}") from exc
    if actual != expected:
        raise RuntimeError(f"{path}: {actual} frames, expected {expected}")


def build_static_clip(duration: float, key: str, frames: int | None = None) -> pathlib.Path:
    out = CLIPS_DIR / f"{key}.mp4"
    frames = round(duration * FPS) if frames is None else frames
    _run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(WORK / "grid.png"),
          "-frames:v", str(frames), "-vf", f"scale={CANVAS_W}:{CANVAS_H}", *ENCODE, str(out)])
    return out


def build_zoom_clip(duration: float, key: str, cx: int, cy: int) -> pathlib.Path:
    out = CLIPS_DIR / f"{key}.mp4"
    n_frames = max(int(round(duration * FPS)), EASE_FRAMES * 2 + 1)
    zoom, x, y = zoompan_expr(cx, cy, n_frames)
    vf = (f"zoompan=z='{zoom}':x='{x}':y='{y}':d={n_frames}:"
          f"s={CANVAS_W}x{CANVAS_H}:fps={FPS}")
    _run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(WORK / "grid.png"),
          "-vf", vf, "-t", f"{duration:.3f}", *ENCODE, str(out)])
    return out


def add_reminder_overlay(clip_path: pathlib.Path, duration: float) -> None:
    """Composite the subscribe/like badge onto an existing clip in place: fade in,
    hold, fade out, timed relative to that clip's own start (not the video timeline).

    Bounds the output with an explicit `-t {duration}` rather than `-shortest`: the
    badge input is an infinitely-looped image (`-loop 1`), and `-shortest` does not
    reliably terminate encoding at the main input's EOF once both streams are merged
    through a filter_complex — it ran unbounded past 6+ hours of "6-second" output in
    testing.
    """
    if not REMINDER_PATH.exists():
        raise FileNotFoundError(
            f"missing {REMINDER_PATH} — run scripts/generate_channel_branding.py once")
    fade_out_start = REMINDER_DELAY + REMINDER_FADE + REMINDER_HOLD
    fade_out_end = fade_out_start + REMINDER_FADE
    filter_complex = (
        f"[1:v]format=rgba,"
        f"fade=t=in:st={REMINDER_DELAY}:d={REMINDER_FADE}:alpha=1,"
        f"fade=t=out:st={fade_out_start}:d={REMINDER_FADE}:alpha=1[badge];"
        f"[0:v][badge]overlay=W-w-{REMINDER_MARGIN}:{REMINDER_MARGIN}:"
        f"enable='between(t,{REMINDER_DELAY},{fade_out_end})'[outv]"
    )
    tmp = clip_path.with_suffix(".tmp.mp4")
    _run(["ffmpeg", "-y", "-i", str(clip_path), "-loop", "1", "-i", str(REMINDER_PATH),
          "-filter_complex", filter_complex, "-map", "[outv]", "-t", f"{duration:.3f}",
          *ENCODE, str(tmp)])
    tmp.replace(clip_path)


def card_image(text: str, path: pathlib.Path) -> None:
    """Cairo + RAQM shape a sourced Arabic text card; no generated lettering."""
    import build_grid
    if not pil_features.check("raqm"):
        raise RuntimeError("Pillow RAQM is needed for correctly shaped Arabic cards")
    image = Image.new("RGB", (CANVAS_W, CANVAS_H), (18, 18, 24))
    draw = ImageDraw.Draw(image)
    font = build_grid.load_font(84)
    if draw.textlength(text, font=font, direction="rtl") > CANVAS_W - 240:
        raise ValueError("Arabic card text too wide for canvas")
    draw.text((CANVAS_W // 2, CANVAS_H // 2), text, font=font, fill=(245, 245, 245),
              anchor="mm", direction="rtl")
    image.save(path)


def shot_command(shot: dict, job: pathlib.Path, frames: int, output: pathlib.Path,
                 card: pathlib.Path | None = None,
                 transition: tuple[str, int, int] | None = None) -> list[str]:
    """One CFR encoded shot. Frame counts, not rounded seconds, drive concat timing."""
    if shot["kind"] == "text":
        assert card is not None
        source = card
        vf = f"scale={CANVAS_W}:{CANVAS_H},format=yuv420p"
    else:
        source = job / shot["asset"]
        crop = shot.get("crop")
        prefix = f"crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}," if crop else ""
        vf = prefix + (f"scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,"
                       f"crop={CANVAS_W}:{CANVAS_H},setsar=1,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(source)]
    if transition is None:
        cmd += ["-vf", vf]
    else:
        edge, cx, cy = transition
        if frames <= EASE_FRAMES:
            raise ValueError("Transition shot too short")
        if edge == "in":
            zoom = f"min({MAX_ZOOM},1+({MAX_ZOOM}-1)*on/{EASE_FRAMES})"
            fade = f"fade=t=out:st=0:d={EASE_FRAMES/FPS:.6f}:alpha=1"
        elif edge == "out":
            zoom = (f"max(1,{MAX_ZOOM}-({MAX_ZOOM}-1)*"
                    f"max(0,on-({frames}-{EASE_FRAMES}))/{EASE_FRAMES})")
            fade = (f"fade=t=in:st={(frames-EASE_FRAMES)/FPS:.6f}:"
                    f"d={EASE_FRAMES/FPS:.6f}:alpha=1")
        else:
            raise ValueError("Invalid transition edge")
        x = f"max(0,min({cx}-(iw/zoom/2),iw-iw/zoom))"
        y = f"max(0,min({cy}-(ih/zoom/2),ih-ih/zoom))"
        graph = (f"[0:v]{vf}[base];[1:v]"
                 f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:"
                 f"s={CANVAS_W}x{CANVAS_H}:fps={FPS},format=rgba,{fade}[grid];"
                 f"[base][grid]overlay=0:0:shortest=1,format=yuv420p[out]")
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", str(job / "grid.png"),
                "-filter_complex", graph, "-map", "[out]"]
    return cmd + ["-frames:v", str(frames), "-an", *ENCODE, str(output)]


def build_story_clip(entry: dict, shots: list[dict]) -> pathlib.Path:
    key = entry["key"]
    origin = round(float(entry["start"]) * FPS)
    total_frames = round(float(entry["end"]) * FPS) - origin
    boundaries = [0] + [round(entry["words"][s["word_index"]]["start"] * FPS) - origin
                        for s in shots[1:]] + [total_frames]
    if any(b <= a for a, b in zip(boundaries, boundaries[1:])):
        raise ValueError(f"{key}: shot frame boundaries overlap")
    positions = json.loads((WORK / "bubble_positions.json").read_text(encoding="utf-8"))
    point = positions[key.removeprefix("sub")]
    parts = []
    for i, shot in enumerate(shots):
        out = CLIPS_DIR / f"{key}_shot{i:02d}.mp4"
        card = CLIPS_DIR / f"{key}_card{i:02d}.png" if shot["kind"] == "text" else None
        if card:
            card_image(shot["text"], card)
        transition = (("in", point["cx"], point["cy"]) if i == 0 else
                      ("out", point["cx"], point["cy"]) if i == len(shots) - 1 else None)
        _run(shot_command(shot, WORK, boundaries[i + 1] - boundaries[i], out, card,
                          transition))
        parts.append(out)
    return concat_parts(key, parts)


def concat_parts(key: str, parts: list[pathlib.Path]) -> pathlib.Path:
    listing = CLIPS_DIR / f"{key}_parts.txt"
    listing.write_text("\n".join(f"file '{p.resolve()}'" for p in parts) + "\n", encoding="utf-8")
    out = CLIPS_DIR / f"{key}.mp4"
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
          "-c", "copy", str(out)])
    return out


def intro_cuts(entry: dict, pictures: int, total: int) -> list[int]:
    """Frame boundaries: one picture per cut on a spoken word, then the grid for GRID_HOLD."""
    origin = float(entry["start"])
    starts = [round((float(w["start"]) - origin) * FPS) for w in entry["words"]]
    end = total - round(GRID_HOLD * FPS)
    cuts = [0]
    for i in range(1, pictures + 1):
        target = end * i / pictures
        cut = min(starts, key=lambda s: abs(s - target))
        if cut - cuts[-1] >= FPS and total - cut >= FPS:
            cuts.append(cut)
    return cuts + [total]


def build_intro_clip(entry: dict, segments: dict, frames: int) -> pathlib.Path:
    """A fast teaser of one picture per chapter, ending on the chapter grid."""
    teasers = [segments[key][2] for key in visual_plan.STORY_KEYS if segments[key][2].get("asset")]
    cuts = intro_cuts(entry, len(teasers), frames)
    grid = {"kind": "image", "asset": "grid.png"}
    parts = []
    for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
        shot = grid if i == len(cuts) - 2 else teasers[i]
        out = CLIPS_DIR / f"intro_shot{i:02d}.mp4"
        _run(shot_command(shot, WORK, b - a, out))
        parts.append(out)
    return concat_parts("intro", parts)


def main() -> None:
    timeline = json.loads((WORK / "timeline.json").read_text(encoding="utf-8"))
    record = visual_plan.validate(WORK, timeline)
    plan = json.loads((WORK / "visual_plan.json").read_text(encoding="utf-8"))
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)

    clip_order = []
    for entry in timeline:
        key, duration = entry["key"], entry["duration"]
        frames = round(float(entry["end"]) * FPS) - round(float(entry["start"]) * FPS)
        if frames <= 0:
            raise ValueError(f"{key}: nonpositive frame duration")
        if key.startswith("sub"):
            out = build_story_clip(entry, plan["segments"][key])
            print(f"  {key}: {len(plan['segments'][key])} word-timed visual moments for {duration:.2f}s")
            if key == REMINDER_KEY:
                add_reminder_overlay(out, frames / FPS)
                print(f"  {key}: composited subscribe/like reminder overlay")
        elif key == "intro":
            out = build_intro_clip(entry, plan["segments"], frames)
            print(f"  {key}: chapter teaser, then grid, for {duration:.2f}s")
        else:  # the outro stays on the full grid
            out = build_static_clip(duration, key, frames)
            print(f"  {key}: static for {duration:.2f}s")
        assert_clip_frames(out, frames)
        clip_order.append(str(out.resolve()).replace("\\", "/"))

    (WORK / "video_concat.txt").write_text(
        "\n".join(f"file '{p}'" for p in clip_order) + "\n", encoding="utf-8")
    (WORK / "visual_attribution.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Built {len(clip_order)} clips")


def _self_check() -> None:
    words = [{"start": 5 + i * .6} for i in range(36)]
    cuts = intro_cuts({"start": 5, "words": words}, 8, 22 * FPS)
    assert len(cuts) == 10 and cuts[0] == 0 and cuts[-1] == 660, cuts
    assert all(b - a >= FPS for a, b in zip(cuts, cuts[1:])), cuts
    """ponytail: renders real clips and reads back the frame at peak zoom — an off-by-one
    row/column in the zoom target is invisible until someone actually looks at it."""
    import build_grid
    from PIL import Image

    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(exist_ok=True)

    # A grid whose 8 cells each hold a distinct solid colour, so the zoomed frame
    # says exactly which bubble ffmpeg actually framed.
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
              (255, 0, 255), (0, 255, 255), (255, 128, 0), (128, 0, 255)]
    probe = Image.new("RGB", (CANVAS_W, CANVAS_H), (0, 0, 0))
    for i, color in enumerate(colors):
        cx, cy = build_grid.bubble_center(i)
        r = build_grid.BUBBLE_D // 2
        probe.paste(Image.new("RGB", (2 * r, 2 * r), color), (cx - r, cy - r))

    grid_path = WORK / "grid.png"
    backup = grid_path.with_suffix(".png.bak")
    if grid_path.exists():
        grid_path.replace(backup)
    try:
        probe.save(grid_path)
        for i in (0, 5, 7):     # first, a middle one, and the far corner
            cx, cy = build_grid.bubble_center(i)
            build_zoom_clip(3.0, f"selfcheck{i}", cx, cy)
            frame = CLIPS_DIR / f"selfcheck{i}.png"
            _run(["ffmpeg", "-y", "-ss", "1.5", "-i", str(CLIPS_DIR / f"selfcheck{i}.mp4"),
                  "-frames:v", "1", str(frame)])
            img = Image.open(frame).convert("RGB")
            px, py = frame_pos(cx, cy)
            got = img.getpixel((min(px, CANVAS_W - 1), min(py, CANVAS_H - 1)))
            # yuv420p round-trips colours a few levels off, hence the tolerance
            near = lambda a, b: all(abs(p - q) <= 12 for p, q in zip(a, b))  # noqa: E731
            assert near(got, colors[i]), (f"bubble {i}: at zoom peak, ({px},{py}) shows {got}, "
                                          f"expected ~{colors[i]} — wrong bubble framed")
            # and it must genuinely fill the frame, not just be present in a corner.
            # A 320px bubble at 1.9x covers ~18% of a 1920x1080 frame; anything well
            # under that means the zoom landed somewhere else.
            data = img.resize((96, 54)).tobytes()
            pixels = [tuple(data[j:j + 3]) for j in range(0, len(data), 3)]
            share = sum(1 for p in pixels if near(p, colors[i])) / len(pixels)
            assert share > 0.12, f"bubble {i}: fills only {share:.0%} of the zoomed frame"
            frame.unlink()
            (CLIPS_DIR / f"selfcheck{i}.mp4").unlink()
    finally:
        grid_path.unlink(missing_ok=True)
        if backup.exists():
            backup.replace(grid_path)
    print("build_zoom_clips self-check ok (zoom target verified on bubbles 0, 5, 7)")


def _self_check_reminder() -> None:
    """ponytail: verifies the badge is actually absent before its window, visible
    during the hold, and gone after — fade-timing math is easy to get off by a
    second and invisible until someone scrubs the render by hand."""
    global REMINDER_PATH
    from PIL import Image, ImageDraw

    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    badge_path = CLIPS_DIR / "selfcheck_badge.png"
    badge = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    ImageDraw.Draw(badge).rectangle((0, 0, 200, 100), fill=(255, 0, 0, 255))
    badge.save(badge_path)

    orig_path = REMINDER_PATH
    REMINDER_PATH = badge_path
    clip = CLIPS_DIR / "selfcheck_reminder.mp4"
    try:
        _run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=black:s={CANVAS_W}x{CANVAS_H}:d=6",
              *ENCODE, str(clip)])
        add_reminder_overlay(clip, 6.0)
        px, py = CANVAS_W - REMINDER_MARGIN - 20, REMINDER_MARGIN + 20
        for t, expect_visible in [(1.0, False), (REMINDER_DELAY + REMINDER_FADE + 0.5, True), (5.8, False)]:
            frame = CLIPS_DIR / f"selfcheck_reminder_{t}.png"
            _run(["ffmpeg", "-y", "-ss", str(t), "-i", str(clip), "-frames:v", "1", str(frame)])
            got = Image.open(frame).convert("RGB").getpixel((px, py))
            is_red = got[0] > 180 and got[1] < 80 and got[2] < 80
            assert is_red == expect_visible, (
                f"t={t}: badge visible={is_red}, expected {expect_visible}, pixel={got}")
            frame.unlink()
    finally:
        REMINDER_PATH = orig_path
        clip.unlink(missing_ok=True)
        badge_path.unlink(missing_ok=True)
    print("build_zoom_clips reminder-overlay self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
        _self_check_reminder()
    else:
        main()
