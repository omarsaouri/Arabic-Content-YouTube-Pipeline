"""Offline 20-second Arabic-captioned render and exact-file private-test probe.

This synthetic diagnostic never uploads and never substitutes for full-run QA.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image
from build_captions import ASS_HEADER
from render_final import ass_filter

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / ".toolchain-bootstrap" / "smoke"


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr[-1500:]}")
    return result


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(folder: Path) -> dict:
    if folder.is_symlink():
        raise ValueError("Synthetic test folder cannot be symlink")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (set(manifest) != {"schema", "test_only", "privacy", "video_sha256", "captions_sha256"}
            or manifest["schema"] != 1 or manifest["test_only"] is not True
            or manifest["privacy"] != "private"):
        raise ValueError("Only an explicit private synthetic test is allowed")
    video, captions = folder / "arabic-20s.mp4", folder / "captions.ass"
    for path in (video, captions):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or linked test file: {path.name}")
    if sha(video) != manifest["video_sha256"] or sha(captions) != manifest["captions_sha256"]:
        raise ValueError("Synthetic test input changed")
    if "أرض الحكايات" not in captions.read_text(encoding="utf-8"):
        raise ValueError("Arabic caption missing")
    probe = json.loads(run(["ffprobe", "-v", "error", "-count_frames", "-show_streams",
                            "-show_format", "-of", "json", str(video)]).stdout)
    streams = probe["streams"]
    visual = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    duration = float(probe["format"]["duration"])
    if (len(visual) != 1 or len(audio) != 1 or
            (visual[0].get("width"), visual[0].get("height")) != (1920, 1080)
            or int(visual[0]["nb_read_frames"]) != 500 or abs(duration - 20) > .1):
        raise ValueError("Synthetic test duration, frames, dimensions or audio invalid")
    run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"])
    frame = folder / "probe.png"
    run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(video),
         "-frames:v", "1", str(frame)])
    image = Image.open(frame).convert("L")
    bbox = image.point(lambda value: 255 if value > 60 else 0).getbbox()
    if not bbox or bbox[2] - bbox[0] < 100 or bbox[3] < 750:
        raise ValueError("Arabic caption not visible near frame bottom")
    return {"video": str(video), "duration": duration, "frames": 500,
            "caption_bbox": bbox, "sha256": sha(video)}


def render(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    captions = folder / "captions.ass"
    captions.write_text(ASS_HEADER +
        "Dialogue: 0,0:00:00.00,0:00:20.00,Caption,,0,0,0,,أرض الحكايات\n",
        encoding="utf-8")
    # libass expects paths relative to the repository root.
    relative = captions.relative_to(ROOT)
    video = folder / "arabic-20s.mp4"
    result = run(["ffmpeg", "-y", "-hide_banner", "-f", "lavfi", "-i",
                  "color=c=0x101820:s=1920x1080:r=25:d=20", "-f", "lavfi", "-i",
                  "sine=frequency=440:sample_rate=48000:duration=20", "-vf",
                  ass_filter(relative, Path("assets/fonts")), "-c:v", "libx264",
                  "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "128k", "-shortest", str(video)])
    if "Glyph 0x0 not found" in result.stderr:
        raise ValueError("Cairo Arabic glyph missing in render")
    (folder / "manifest.json").write_text(json.dumps({"schema": 1, "test_only": True,
        "privacy": "private", "video_sha256": sha(video),
        "captions_sha256": sha(captions)}, indent=2), encoding="utf-8")
    return verify(folder)


if __name__ == "__main__":
    base = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else DEFAULT
    if not base.is_relative_to(ROOT / ".toolchain-bootstrap"):
        sys.exit("FAIL: smoke output must stay in this worktree's .toolchain-bootstrap")
    try:
        outcome = verify(base) if sys.argv[1:] and sys.argv[1] == "--verify" else render(base)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        sys.exit(f"FAIL: {exc}")
    print("PASS: private synthetic Arabic export", json.dumps(outcome, ensure_ascii=False))
