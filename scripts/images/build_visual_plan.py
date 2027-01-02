"""Materialize a reviewed, script-bound story package into a timed visual plan."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

from config import WORK
import visual_plan

PACKAGES = Path("story_packages")


def _word(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Narration anchor must contain text")
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold()
                   if unicodedata.category(c)[0] in ("L", "N"))


def _anchor_index(anchor: str, words: list[dict], previous: int,
                  target: float, tolerance: float, first: bool) -> int:
    if not isinstance(anchor, str) or not anchor.strip() or len(anchor) > 200:
        raise ValueError("Missing or oversized narration anchor")
    tokens = [_word(part) for part in anchor.split()]
    if not tokens or any(not token for token in tokens):
        raise ValueError("Invalid narration anchor")
    actual = [_word(word["text"]) for word in words]
    matches = [i for i in range(previous + 1, len(words) - len(tokens) + 1)
               if actual[i:i + len(tokens)] == tokens]
    if first:
        matches = [i for i in matches if i == 0]
    else:
        matches = [i for i in matches if abs(float(words[i]["start"]) - target) <= tolerance]
    if len(matches) != 1:
        raise ValueError(f"Narration anchor has {len(matches)} matches in its timing window")
    return matches[0]


def build(job: Path, package_root: Path = PACKAGES) -> dict:
    script_path = job / "script.json"
    timeline_path = job / "timeline.json"
    if script_path.is_symlink() or timeline_path.is_symlink():
        raise ValueError("Script and timeline must be regular job files")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    plan_path = job / "visual_plan.json"
    if plan_path.exists() or plan_path.is_symlink():
        # An explicit plan is authoritative, including an invalid one: never replace it.
        result = visual_plan.validate(job, timeline)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if "package_sha256" in plan:
            script_hash = visual_plan.digest(script_path)
            if plan.get("script_sha256") != script_hash:
                raise ValueError("Script changed after reviewed plan creation")
            package_file = package_root / script_hash / "package.json"
            if (package_root.is_symlink() or package_file.parent.is_symlink()
                    or package_file.is_symlink()):
                raise ValueError("Reviewed package path is unsafe")
            if not package_file.is_file() or visual_plan.digest(package_file) != plan["package_sha256"]:
                raise ValueError("Reviewed package changed after plan creation")
        return result
    script_hash = visual_plan.digest(script_path)
    package_dir = package_root / script_hash
    if package_root.is_symlink() or package_dir.is_symlink() or not package_dir.is_dir():
        raise FileNotFoundError(f"Missing reviewed story package for script {script_hash}")
    package_file = package_dir / "package.json"
    if package_file.is_symlink() or not package_file.is_file():
        raise FileNotFoundError("Missing regular reviewed package.json")
    package_hash = visual_plan.digest(package_file)
    package = json.loads(package_file.read_text(encoding="utf-8"))
    review = package.get("review") if isinstance(package, dict) else None
    if (not isinstance(package, dict) or package.get("schema") != 1 or package.get("script_sha256") != script_hash
            or not isinstance(review, dict) or review.get("script_sha256") != script_hash
            or not all(isinstance(review.get(k), str) and review[k].strip()
                       for k in ("reviewer", "reviewed_at"))
            or review.get("rights_checked") is not True or review.get("safety_checked") is not True):
        raise ValueError("Story package lacks script-bound review evidence")
    try:
        reviewed_at = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Invalid review timestamp") from exc
    if reviewed_at.tzinfo is None:
        raise ValueError("Review timestamp needs timezone")
    if not isinstance(package.get("segments"), dict) or set(package["segments"]) != set(visual_plan.STORY_KEYS):
        raise ValueError("Story package needs exactly sub0 through sub7")
    entries = {entry["key"]: entry for entry in timeline}
    plan = {"schema": 1, "script_sha256": script_hash,
            "package_sha256": package_hash, "review": review, "segments": {}}
    assets: dict[str, str] = {}
    for key in visual_plan.STORY_KEYS:
        if key not in entries:
            raise ValueError(f"Missing narration segment {key}")
        entry = entries[key]
        shots = package["segments"][key]
        if not isinstance(shots, list) or len(shots) != 10:
            raise ValueError(f"{key}: exactly ten reviewed shots required")
        previous = -1
        aligned = []
        for i, shot in enumerate(shots):
            if not isinstance(shot, dict):
                raise ValueError(f"{key}: malformed reviewed shot")
            if "word_index" in shot:
                raise ValueError(f"{key}: package must supply narration anchors, not indices")
            target = float(entry["start"]) + i * float(entry["duration"]) / 10
            index = _anchor_index(shot.get("anchor"), entry["words"], previous,
                                  target, float(entry["duration"]) / 25, i == 0)
            previous = index
            aligned_shot = {k: v for k, v in shot.items() if k != "anchor"}
            aligned_shot["word_index"] = index
            if shot.get("kind") in ("image", "detail"):
                value = shot.get("asset")
                if not isinstance(value, str) or not re.fullmatch(r"visual_assets/[A-Za-z0-9._/-]+", value):
                    raise ValueError(f"{key}: invalid asset path")
                source = visual_plan.asset_path(package_dir, value)
                sha = shot.get("sha256")
                if not isinstance(sha, str) or not visual_plan.SHA256.fullmatch(sha) or visual_plan.digest(source) != sha:
                    raise ValueError(f"{key}: reviewed asset hash mismatch")
                if value in assets and assets[value] != sha:
                    raise ValueError(f"{key}: conflicting asset hashes")
                assets[value] = sha
            aligned.append(aligned_shot)
        plan["segments"][key] = aligned
    asset_dir = package_dir / "visual_assets"
    present = {p.relative_to(package_dir).as_posix() for p in asset_dir.rglob("*") if p.is_file()}
    if any(p.is_symlink() for p in asset_dir.rglob("*")) or present != set(assets):
        raise ValueError("Package assets differ from reviewed shot inventory")
    # Validate against an isolated candidate before touching the job.
    with tempfile.TemporaryDirectory(prefix=".visual_candidate_", dir=job) as scratch:
        candidate = Path(scratch)
        for value in assets:
            destination = candidate / value
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(visual_plan.asset_path(package_dir, value), destination)
        candidate_plan = candidate / "visual_plan.json"
        candidate_plan.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        record = visual_plan.validate(candidate, timeline)
        if visual_plan.digest(package_file) != package_hash or visual_plan.digest(script_path) != script_hash:
            raise ValueError("Reviewed package or script changed during plan build")
        installed = job / "visual_assets"
        if installed.exists() or installed.is_symlink():
            if installed.is_symlink() or not installed.is_dir():
                raise ValueError("Existing visual assets are unsafe")
            existing = {p.relative_to(job).as_posix() for p in installed.rglob("*") if p.is_file()}
            if existing != set(assets) or any(visual_plan.digest(visual_plan.asset_path(job, p)) != sha
                                                  for p, sha in assets.items()):
                raise ValueError("Existing visual assets differ from reviewed package")
        else:
            os.replace(candidate / "visual_assets", installed)
        # Exclusive creation prevents a concurrent/manual plan from being overwritten.
        # Linking a fully written file is atomic and fails if a plan appeared meanwhile.
        os.link(candidate_plan, plan_path)
    return visual_plan.validate(job, timeline)


def main() -> None:
    try:
        result = build(WORK)
    except FileNotFoundError as exc:
        if "Missing reviewed story package" not in str(exc):
            raise
        # An absent exact-script package is the only path to automatic Commons
        # discovery. Invalid/manual packages and existing plans always hold.
        from fetch_licensed_visuals import build as fetch
        result = fetch(WORK)
    print(f"Visual plan ready: {len(result['shots'])} licensed shots; SHA-256 {result['plan_sha256']}")


if __name__ == "__main__":
    main()
