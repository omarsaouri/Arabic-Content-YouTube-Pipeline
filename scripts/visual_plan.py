"""Validate a job's word-timed visual plan before any rendering."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from PIL import Image

STORY_KEYS = [f"sub{i}" for i in range(8)]
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
ARABIC = re.compile(r"[ء-ي]")
LICENSES = ({"CC0-1.0", "Public Domain"} |
            {f"CC-BY-{v}" for v in ("2.0", "2.5", "3.0", "4.0")} |
            {f"CC-BY-SA-{v}" for v in ("2.0", "2.5", "3.0", "4.0")})
FPS = 30
MIN_IMAGES = 5          # different pictures per segment in an automatic plan
MOMENTS = range(8, 11)  # visual changes per segment
AUTO_SOURCE = "Wikimedia Commons metadata and labelled generated scenes"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def asset_path(job: Path, value: str) -> Path:
    if not isinstance(value, str) or not re.fullmatch(r"visual_assets/[A-Za-z0-9._/-]+", value):
        raise ValueError("Visual asset must be a relative visual_assets path")
    if any(part in (".", "..") for part in Path(value).parts):
        raise ValueError("Visual asset path traversal")
    path = job / value
    if not path.resolve().is_relative_to(job.resolve()):
        raise ValueError("Visual asset escapes job")
    if any((job / Path(*Path(value).parts[:i])).is_symlink()
           for i in range(1, len(Path(value).parts) + 1)):
        raise ValueError("Symlinked visual asset")
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or invalid visual asset {value}")
    return path


def _text(value: object, label: str) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > 500
            or any(c in value for c in "\r\n\x00")):
        raise ValueError(f"Missing or invalid {label}")
    return value.strip()


def validate(job: Path, timeline: list[dict]) -> dict:
    path = job / "visual_plan.json"
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f"Missing {path}; licensed visual plan required")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or plan.get("schema") != 1 or not isinstance(plan.get("segments"), dict):
        raise ValueError("Invalid visual plan schema")
    if "auto_source" in plan and (plan.get("auto_source") != AUTO_SOURCE
            or plan.get("script_sha256") != digest(job / "script.json")
            or plan.get("timeline_sha256") != digest(job / "timeline.json")):
        raise ValueError("Automated visual plan no longer matches script or timing")
    if set(plan["segments"]) != set(STORY_KEYS):
        raise ValueError("Visual plan needs sub0 through sub7 exactly")
    entries = {e["key"]: e for e in timeline}
    if set(STORY_KEYS) - entries.keys():
        raise ValueError("Missing story timeline")
    fingerprints: set[tuple] = set()
    crops_by_asset: dict[str, list[tuple[int, int, int, int]]] = {}
    moment_ids: set[str] = set()
    sources: dict[str, dict] = {}
    grid: dict[str, dict] = {}
    for key in STORY_KEYS:
        entry = entries[key]
        words = entry.get("words", [])
        shots = plan["segments"][key]
        if not isinstance(shots, list) or len(shots) not in MOMENTS or len(words) < len(shots):
            raise ValueError(f"{key}: eight to ten shots and as many timed words required")
        if "auto_source" in plan and len({s.get("sha256") for s in shots
                                          if isinstance(s, dict) and s.get("sha256")}) < MIN_IMAGES:
            raise ValueError(f"{key}: fewer than {MIN_IMAGES} different images")
        previous_index = -1
        duration = float(entry["duration"])
        if duration < 40 or abs(duration - (float(entry["end"]) - float(entry["start"]))) > .02:
            raise ValueError(f"{key}: invalid segment duration")
        for i, shot in enumerate(shots):
            if not isinstance(shot, dict):
                raise ValueError(f"{key}: invalid shot")
            moment = _text(shot.get("id"), "moment id")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", moment) or moment in moment_ids:
                raise ValueError(f"{key}: repeated or invalid moment id")
            moment_ids.add(moment)
            index = shot.get("word_index")
            if type(index) is not int or index <= previous_index or index >= len(words):
                raise ValueError(f"{key}: word indices must strictly increase")
            previous_index = index
            start = float(words[index]["start"])
            if not math.isfinite(start) or not float(entry["start"]) <= start < float(entry["end"]):
                raise ValueError(f"{key}: word outside segment")
            offset = start - float(entry["start"])
            if i == 0:
                if index != 0 or offset > 1.5:
                    raise ValueError(f"{key}: first shot must begin at first word")
            elif abs(offset - i * duration / len(shots)) > duration / 25:
                raise ValueError(f"{key}: shot {i} misses its narration window")
            kind = shot.get("kind")
            if kind not in ("image", "detail", "text"):
                raise ValueError(f"{key}: invalid shot kind")
            source = shot.get("source")
            if not isinstance(source, dict):
                raise ValueError(f"{key}: source record missing")
            if source.get("generated") is True:
                # Generated scenes carry their own label so they can never pass as archive photos.
                if set(source) != {"generated", "tool", "prompt", "claim"} or kind == "text":
                    raise ValueError(f"{key}: invalid generated source record")
                for field in ("tool", "prompt", "claim"):
                    _text(source[field], f"source {field}")
            else:
                for field in ("url", "title", "creator", "credit", "license", "license_url", "claim"):
                    _text(source.get(field), f"source {field}")
            if source.get("generated") is True:
                pass
            elif not source["url"].startswith("https://") or not source["license_url"].startswith("https://"):
                raise ValueError(f"{key}: source and license URLs must use HTTPS")
            if source.get("generated") is not True and source["license"] not in LICENSES:
                raise ValueError(f"{key}: unsupported license")
            if kind == "text":
                value = _text(shot.get("text"), "sourced card text")
                if not ARABIC.search(value) or len(value) > 90 or any(c in value for c in "{}\\\n"):
                    raise ValueError(f"{key}: invalid Arabic card text")
                fingerprint = ("text", value)
            else:
                path = asset_path(job, shot.get("asset"))
                expected = shot.get("sha256")
                if not isinstance(expected, str) or not SHA256.fullmatch(expected) or digest(path) != expected:
                    raise ValueError(f"{key}: asset hash mismatch")
                with Image.open(path) as img:
                    img.verify()
                with Image.open(path) as img:
                    width, height = img.size
                if width < 640 or height < 360:
                    raise ValueError(f"{key}: image too small")
                crop = shot.get("crop")
                if kind == "detail":
                    if (not isinstance(crop, list) or len(crop) != 4 or
                            any(type(v) is not int for v in crop)):
                        raise ValueError(f"{key}: detail needs [x,y,w,h] crop")
                    x, y, w, h = crop
                    if x < 0 or y < 0 or w < 320 or h < 180 or x + w > width or y + h > height:
                        raise ValueError(f"{key}: invalid detail crop")
                    if w * h > width * height * .55:
                        raise ValueError(f"{key}: detail crop is too close to full image")
                    for px, py, pw, ph in crops_by_asset.get(expected, []):
                        overlap = max(0, min(x + w, px + pw) - max(x, px)) * max(
                            0, min(y + h, py + ph) - max(y, py))
                        if overlap > min(w * h, pw * ph) * .55:
                            raise ValueError(f"{key}: near-duplicate detail crop")
                    crops_by_asset.setdefault(expected, []).append((x, y, w, h))
                    # A small shift of the same source cannot count as another moment.
                    quantized = (x // 80, y // 80, w // 80, h // 80)
                    fingerprint = (expected, quantized)
                else:
                    if crop is not None:
                        raise ValueError(f"{key}: image crop only allowed for detail")
                    fingerprint = (expected, "full")
                asset_record = {"sha256": expected, **source}
                if shot["asset"] in sources and sources[shot["asset"]] != asset_record:
                    raise ValueError(f"{key}: conflicting attribution for one asset")
                sources[shot["asset"]] = asset_record
                if key not in grid:
                    grid[key] = {"shot_id": moment, "asset": shot["asset"],
                                 "sha256": expected, "crop": shot.get("crop"), "source": source}
            if fingerprint in fingerprints:
                raise ValueError(f"{key}: repeated visual content")
            fingerprints.add(fingerprint)
        if key not in grid:
            raise ValueError(f"{key}: an image is needed for the grid")
    return {"schema": 1, "plan_sha256": digest(path), "sources": sources, "grid": grid,
            "shots": [{"segment": key, "id": shot["id"], "kind": shot["kind"],
                       "word_index": shot["word_index"], "word_start": entries[key]["words"][shot["word_index"]]["start"],
                       "frame_start": (0 if i == 0 else
                                       round(entries[key]["words"][shot["word_index"]]["start"] * FPS)
                                       - round(entries[key]["start"] * FPS)),
                       "asset": shot.get("asset"), "sha256": shot.get("sha256"),
                       "crop": shot.get("crop"), "text": shot.get("text"),
                       "source": shot["source"]}
                      for key in STORY_KEYS for i, shot in enumerate(plan["segments"][key])]}
