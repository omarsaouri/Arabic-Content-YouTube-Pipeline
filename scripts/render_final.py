"""Stage 6 — mux the video timeline, voiceover and burned-in captions into the upload."""
import pathlib
import subprocess
import sys

WORK = pathlib.Path("work")
FONTS_DIR = pathlib.Path("assets/fonts")
OUT = WORK / "final_video.mp4"

CRF = "20"
PRESET = "medium"
AUDIO_BITRATE = "192k"


def ass_filter(ass_path: pathlib.Path, fonts_dir: pathlib.Path) -> str:
    r"""Build the `ass` filter argument.

    `fontsdir` is required because Cairo lives in this repo rather than in the system
    font set libass would otherwise search — without it captions render as blank boxes.

    Paths must be relative: ffmpeg splits filter options on `:`, and a Windows drive
    letter inside a `key=value` option (`fontsdir=C:/...`) needs a second level of
    escaping that ffmpeg's parser handles inconsistently. run_pipeline.sh cd's to the
    project root, so relative paths always resolve.
    """
    for path in (ass_path, fonts_dir):
        if path.is_absolute():
            raise ValueError(f"ass filter needs a relative path, got {path}")
    return f"ass={ass_path.as_posix()}:fontsdir={fonts_dir.as_posix()}"


def probe_duration(path: pathlib.Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def main() -> None:
    video, audio = WORK / "video_timeline.mp4", WORK / "voiceover.mp3"
    captions = WORK / "captions.ass"
    for path in (video, audio, captions):
        if not path.exists():
            raise FileNotFoundError(f"missing {path} — earlier stages must run first")

    cmd = [
        "ffmpeg", "-y",
        "-i", str(video),
        "-i", str(audio),
        "-vf", ass_filter(captions, FONTS_DIR),
        "-c:v", "libx264", "-preset", PRESET, "-crf", CRF, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", AUDIO_BITRATE,
        "-map", "0:v:0", "-map", "1:a:0",
        "-shortest", "-movflags", "+faststart",
        str(OUT),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg render failed ({proc.returncode}):\n{proc.stderr[-3000:]}")

    # A truncated render is exactly the kind of thing that only shows up on YouTube.
    rendered, expected = probe_duration(OUT), probe_duration(audio)
    if abs(rendered - expected) > 1.0:
        raise RuntimeError(f"rendered video is {rendered:.1f}s but the voiceover is "
                           f"{expected:.1f}s — the mux dropped content")

    print(f"Final video rendered: {OUT} ({rendered:.1f}s, {OUT.stat().st_size / 1e6:.1f} MB)")


def _self_check() -> None:
    """ponytail: renders a real frame with real Arabic captions and confirms libass
    found the bundled font — a missing font silently draws empty boxes."""
    import build_captions
    from PIL import Image

    tmp = WORK / "selfcheck"          # relative: see ass_filter's path rule
    tmp.mkdir(parents=True, exist_ok=True)
    ass = tmp / "c.ass"
    lines = build_captions.dialogue_lines([{"text": "الأفلاج", "start": 0.0, "end": 0.8},
                                           {"text": "عُمان", "start": 0.9, "end": 1.6}])
    ass.write_text(build_captions.ASS_HEADER + "\n".join(lines) + "\n", encoding="utf-8")

    blank, captioned = tmp / "b.mp4", tmp / "c.png"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=1920x1080:d=2",
                    "-pix_fmt", "yuv420p", str(blank)], capture_output=True, check=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", str(blank), "-vf", ass_filter(ass, FONTS_DIR),
         "-ss", "0.5", "-frames:v", "1", str(captioned)],
        capture_output=True, text=True)
    assert proc.returncode == 0, f"ass filter failed:\n{proc.stderr[-1500:]}"
    assert "Glyph 0x0 not found" not in proc.stderr, "libass could not find the Cairo font"

    frame = Image.open(captioned).convert("L")
    bbox = frame.point(lambda b: 255 if b > 60 else 0).getbbox()
    assert bbox, "captions did not render onto the frame at all"
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    assert w > 100 and h > 25, f"caption text is suspiciously small: {w}x{h}px"
    assert bbox[3] > frame.height * 0.7, f"captions are not near the bottom: {bbox}"

    try:
        ass_filter(pathlib.Path.cwd() / "x.ass", FONTS_DIR)
        raise AssertionError("expected ValueError for an absolute path")
    except ValueError:
        pass

    for leftover in tmp.iterdir():
        leftover.unlink()
    tmp.rmdir()
    print(f"render_final self-check ok (Arabic captions rendered {w}x{h}px at {bbox})")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
