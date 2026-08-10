import json, pathlib, subprocess

WORK = pathlib.Path("work")
CLIPS_DIR = WORK / "clips"
CLIPS_DIR.mkdir(exist_ok=True)

FPS = 30
CANVAS_W, CANVAS_H = 1920, 1080
MAX_ZOOM = 1.9
EASE_FRAMES = 20   # ~0.67s ease in/out at 30fps

def zoompan_expr(cx: int, cy: int) -> tuple[str, str, str]:
    """Return (zoom_expr, x_expr, y_expr) for a zoompan filter that eases
    in to a close-up centered on (cx, cy) in the source image, holds, then
    eases back out. All expressions are functions of `on` (output frame #)
    and reference the total clip length via ffmpeg's `in`/`d` semantics."""
    zoom = (
        f"if(lte(on,{EASE_FRAMES}),1+({MAX_ZOOM}-1)*on/{EASE_FRAMES},"
        f"if(lte(on,in-{EASE_FRAMES}),{MAX_ZOOM},"
        f"{MAX_ZOOM}-({MAX_ZOOM}-1)*(on-(in-{EASE_FRAMES}))/{EASE_FRAMES}))"
    )
    # Keep the target point centered under the crop window at the current zoom.
    x = f"{cx}-(iw/zoom/2)"
    y = f"{cy}-(ih/zoom/2)"
    return zoom, x, y

def build_static_clip(duration: float, key: str):
    out = CLIPS_DIR / f"{key}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(WORK / "grid.png"),
        "-t", f"{duration:.3f}", "-r", str(FPS),
        "-vf", f"scale={CANVAS_W}:{CANVAS_H}",
        "-pix_fmt", "yuv420p", str(out),
    ], check=True, capture_output=True)

def build_zoom_clip(duration: float, key: str, cx: int, cy: int):
    out = CLIPS_DIR / f"{key}.mp4"
    n_frames = max(int(duration * FPS), EASE_FRAMES * 2 + 1)
    zoom, x, y = zoompan_expr(cx, cy)
    vf = (
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={n_frames}:"
        f"s={CANVAS_W}x{CANVAS_H}:fps={FPS}"
    )
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(WORK / "grid.png"),
        "-vf", vf, "-t", f"{duration:.3f}",
        "-pix_fmt", "yuv420p", str(out),
    ], check=True, capture_output=True)

def main():
    timeline = json.loads((WORK / "timeline.json").read_text())
    positions = json.loads((WORK / "bubble_positions.json").read_text())

    clip_order = []
    for entry in timeline:
        key = entry["key"]
        duration = entry["duration"]
        if key.startswith("sub"):
            idx = int(key.replace("sub", ""))
            pos = positions[str(idx)]
            build_zoom_clip(duration, key, pos["cx"], pos["cy"])
        else:  # intro / outro
            build_static_clip(duration, key)
        clip_order.append(str((CLIPS_DIR / f"{key}.mp4").resolve()))

    concat_txt = WORK / "video_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in clip_order))
    print(f"Built {len(clip_order)} clips")

if __name__ == "__main__":
    main()
