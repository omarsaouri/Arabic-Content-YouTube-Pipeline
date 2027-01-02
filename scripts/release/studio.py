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
from prepared_inputs import write_atomic
from topics import FLOORS, passes
from visual_plan import validate as validate_visual_plan


def digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Expected nonempty file {path.name}")
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def thumbnail(folder: Path, fallback: str) -> Path:
    """The designed thumbnail if that optional stage worked, otherwise the bubble grid."""
    designed = folder / "thumbnail.jpg"
    return designed if designed.exists() or designed.is_symlink() else folder / fallback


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
    timeline = json.loads((job / "timeline.json").read_text(encoding="utf-8"))
    validated = validate_visual_plan(job, timeline)
    record = job / "visual_attribution.json"
    if json.loads(record.read_text(encoding="utf-8")) != validated:
        raise ValueError("Visual attribution no longer matches the plan or assets")
    credits = sorted({f"{shot['source']['credit']} ({shot['source']['license']}): {shot['source']['url']}"
                      for shot in validated["shots"] if not shot["source"].get("generated")})
    description = script["description"]
    description += "\n\nصوت الراوي في هذا الفيديو مولّد بالذكاء الاصطناعي."
    if any(shot["source"].get("generated") for shot in validated["shots"]):
        description += "\n\nالمشاهد المرسومة في هذا الفيديو مولّدة بالذكاء الاصطناعي وليست صورًا تاريخية حقيقية."
    if credits:
        description += "\n\nمصادر الصور والنصوص:\n" + "\n".join(credits)
    if idea.get("sources"):
        description += "\n\nالمصادر:\n" + "\n".join(f"{s['title']}: {s['url']}" for s in idea["sources"])
    if len(description.encode("utf-8")) > 5000:
        raise ValueError("Description plus required visual credits exceeds YouTube limit")
    return {"job": job.name, "topic": idea["topic"], "country": idea["country"],
            "category": idea["category"], "video_title": script["video_title"],
            "description": description, "privacy": "private",
            "video_sha256": digest(job / "final_video.mp4"),
            "thumbnail_sha256": digest(thumbnail(job, "grid.png")),
            "visual_plan_sha256": validated["plan_sha256"],
            "visual_attribution_sha256": digest(record)}


def verify(bundle: Path, info: dict) -> None:
    if (bundle.is_symlink() or json.loads((bundle / "manifest.json").read_text("utf-8")) != info
            or digest(bundle / "video.mp4") != info["video_sha256"]
            or digest(thumbnail(bundle, "thumbnail.png")) != info["thumbnail_sha256"]
            or digest(bundle / "visual_attribution.json") != info["visual_attribution_sha256"]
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
        picture = thumbnail(job, "grid.png")
        shutil.copyfile(picture, tmp / ("thumbnail" + picture.suffix))
        shutil.copyfile(job / "visual_attribution.json", tmp / "visual_attribution.json")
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
