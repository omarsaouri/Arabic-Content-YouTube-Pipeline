"""Publish a complete Studio directory with one same-filesystem rename."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from critique_script import AXES, SCRIPT_QUALITY_FLOOR
from generate_script import validate_script
from jobs import require_job
from topics import FLOORS, passes


def write_atomic(path: Path, payload: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False,
                                     mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            tmp.unlink(missing_ok=True)


def digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Expected nonempty file {path.name}")
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def metadata(job: Path) -> dict:
    idea = json.loads((job / "idea.json").read_text(encoding="utf-8"))
    script = validate_script(json.loads((job / "script.json").read_text(encoding="utf-8")))
    critique = json.loads((job / "script_critique.json").read_text(encoding="utf-8"))
    if not passes({k: idea[k + "_score"] for k in FLOORS}):
        raise ValueError("Failed idea floors")
    if (critique["passed"] is not True or critique["failing_axes"] != [] or
            not all(SCRIPT_QUALITY_FLOOR <= critique["medians"][k] <= 5 for k in AXES)):
        raise ValueError("Failed script critique")
    for key in ("video_title", "description"):
        if not re.search("[ء-ي]", script[key]) or any(c in script[key] for c in "<>"):
            raise ValueError("Invalid Arabic metadata")
    if len(script["description"].encode("utf-8")) > 5000:
        raise ValueError("Description too long")
    return {"job": job.name, "topic": idea["topic"], "country": idea["country"],
            "category": idea["category"], "video_title": script["video_title"],
            "description": script["description"], "privacy": "private",
            "video_sha256": digest(job / "final_video.mp4"),
            "thumbnail_sha256": digest(job / "grid.png")}


def verify(bundle: Path, info: dict) -> None:
    if (bundle.is_symlink() or json.loads((bundle / "manifest.json").read_text("utf-8")) != info
            or digest(bundle / "video.mp4") != info["video_sha256"]
            or digest(bundle / "thumbnail.png") != info["thumbnail_sha256"]
            or (bundle / "title.txt").read_text("utf-8") != info["video_title"]
            or (bundle / "description.txt").read_text("utf-8") != info["description"]):
        raise ValueError("Studio bundle changed")


def export(job: Path) -> dict:
    info = metadata(job)
    target = job / "studio"
    if target.exists():
        verify(target, info)
        return info
    with tempfile.TemporaryDirectory(dir=job, prefix=".studio-") as folder:
        tmp = Path(folder)
        shutil.copyfile(job / "final_video.mp4", tmp / "video.mp4")
        shutil.copyfile(job / "grid.png", tmp / "thumbnail.png")
        (tmp / "title.txt").write_text(info["video_title"], encoding="utf-8")
        (tmp / "description.txt").write_text(info["description"], encoding="utf-8")
        write_atomic(tmp / "manifest.json", info)
        verify(tmp, info)
        tmp.rename(target)
    return info


if __name__ == "__main__":
    job = require_job()
    export(job)
    print("Private Studio bundle ready", job / "studio")
