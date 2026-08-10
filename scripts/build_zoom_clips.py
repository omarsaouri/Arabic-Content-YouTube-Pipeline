"""Stage 5b — one video clip per narration segment: static grid, or ease-in zoom on a bubble."""
import json
import pathlib
import subprocess
import sys

WORK = pathlib.Path("work")
CLIPS_DIR = WORK / "clips"

FPS = 30
CANVAS_W, CANVAS_H = 1920, 1080
MAX_ZOOM = 1.9
EASE_FRAMES = 20   # ~0.67s ease in/out at 30fps
ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]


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


def build_static_clip(duration: float, key: str) -> pathlib.Path:
    out = CLIPS_DIR / f"{key}.mp4"
    _run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(WORK / "grid.png"),
          "-t", f"{duration:.3f}", "-vf", f"scale={CANVAS_W}:{CANVAS_H}", *ENCODE, str(out)])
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


def main() -> None:
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    timeline = json.loads((WORK / "timeline.json").read_text(encoding="utf-8"))
    positions = json.loads((WORK / "bubble_positions.json").read_text(encoding="utf-8"))

    clip_order = []
    for entry in timeline:
        key, duration = entry["key"], entry["duration"]
        if key.startswith("sub"):
            pos = positions[key.removeprefix("sub")]
            out = build_zoom_clip(duration, key, pos["cx"], pos["cy"])
            print(f"  {key}: zoom -> ({pos['cx']},{pos['cy']}) for {duration:.2f}s")
        else:  # intro / outro stay on the full grid
            out = build_static_clip(duration, key)
            print(f"  {key}: static for {duration:.2f}s")
        clip_order.append(str(out.resolve()).replace("\\", "/"))

    (WORK / "video_concat.txt").write_text(
        "\n".join(f"file '{p}'" for p in clip_order) + "\n", encoding="utf-8")
    print(f"Built {len(clip_order)} clips")


def _self_check() -> None:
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


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
