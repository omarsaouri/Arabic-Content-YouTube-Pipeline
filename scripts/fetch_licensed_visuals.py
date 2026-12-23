"""Build a conservative, job-bound Commons visual plan from narration and timing.

Commons metadata is evidence for the private trial, not a human rights or facts review.
No partial plan is published if any segment lacks four suitable source images.
"""
from __future__ import annotations

import html
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.parse import urlparse

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError
import requests

from config import WORK
from visual_plan import STORY_KEYS, digest, validate
import visual_query

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "ArabicContentPipeline/1.0 (licensed private documentary; contact: Commons file discussion)"}
MAX_BYTES = 12_000_000
IMAGE_CACHE_DIR = Path(".cache/pipeline/commons-images")
IMAGE_CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
GENERIC = visual_query.GENERIC_PLACE | {"the", "of"}
UNSAFE = {"prophet", "muhammad", "mohammed", "companion", "sahaba", "ai-generated",
          "midjourney", "stable diffusion", "illustration", "cartoon", "painting", "drawing"}
LICENSE_URLS = {
    **{f"CC-BY-{v}": f"https://creativecommons.org/licenses/by/{v}/"
       for v in ("2.0", "2.5", "3.0", "4.0")},
    **{f"CC-BY-SA-{v}": f"https://creativecommons.org/licenses/by-sa/{v}/"
       for v in ("2.0", "2.5", "3.0", "4.0")},
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
}


def plain(value: object) -> str:
    text = re.sub(r"<[^>]*>", " ", str(value or ""))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def meta(info: dict, key: str) -> str:
    return plain(info.get("extmetadata", {}).get(key, {}).get("value", ""))


def license_record(info: dict) -> tuple[str, str] | None:
    if meta(info, "NonFree").lower() in ("1", "true"):
        return None
    name = meta(info, "LicenseShortName").upper().replace(" ", "-").replace("CC-ZERO", "CC0")
    if name not in LICENSE_URLS:
        return None
    expected = LICENSE_URLS[name]
    actual = meta(info, "LicenseUrl").replace("http://", "https://", 1)
    if actual.rstrip("/") != expected.rstrip("/"):
        return None
    return name, expected


def candidate(page: dict, evidence: dict) -> tuple[str, dict, tuple[str, str] | None] | None:
    info = (page.get("imageinfo") or [{}])[0]
    if info.get("mime") not in ("image/jpeg", "image/png"):
        return None
    rights = license_record(info)
    title = plain(page.get("title", ""))
    description = meta(info, "ImageDescription")
    artist = meta(info, "Artist")
    credit = meta(info, "Credit")
    text = f"{title} {description}".casefold()
    if (not rights or not artist or len(artist) > 80 or not description
            or not credit or len(credit) > 500
            or meta(info, "Restrictions")
            or any(term in text for term in UNSAFE)):
        return None
    subject = evidence["subject_en"]
    place = evidence["place_en"]
    expected_year = evidence["event_year"]
    found_years = {int(token) for token in visual_query.YEAR.findall(text)}
    named_locations = {name.casefold() for name in re.findall(
        r"\b(?:in|at|near)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9-]*)\b",
        f"{title} {description}", flags=re.IGNORECASE)
        if name.casefold() not in GENERIC}
    place_tokens = {part.casefold() for part in place.split()}
    if (any(not visual_query.whole(field, subject) or not visual_query.place_match(field, place)
            or (expected_year is not None and expected_year not in
                {int(token) for token in visual_query.YEAR.findall(field)})
            for field in (title, description))
            or (found_years != ({expected_year} if expected_year is not None else set()))
            or named_locations - place_tokens):
        return None
    url = info.get("descriptionurl", "")
    image_url = info.get("thumburl") or info.get("url", "")
    if (urlparse(url).hostname != "commons.wikimedia.org"
            or urlparse(image_url).hostname != "upload.wikimedia.org"
            or not url.startswith("https://") or not image_url.startswith("https://")):
        return None
    source = {"url": url, "title": title[:500], "creator": artist,
              "credit": credit, "license": rights[0], "license_url": rights[1],
              "claim": f"Commons describes the image as {description[:430]}"[:500]}
    if any(not value or "\n" in value or "\r" in value for value in source.values()):
        return None
    sha1, timestamp = info.get("sha1"), info.get("timestamp")
    revision = None
    if (isinstance(sha1, str) and re.fullmatch(r"[0-9a-f]{40}", sha1)
            and isinstance(timestamp, str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp)):
        revision = (sha1, timestamp)
    return image_url, source, revision


def search(prompt: str, evidence: dict, session: requests.Session
           ) -> list[tuple[str, dict, tuple[str, str] | None]]:
    evidence = visual_query.validate(prompt, evidence)
    query = f"{evidence['subject_en']} {evidence['place_en']}"
    if evidence["event_year"] is not None:
        query += f" {evidence['event_year']}"
    response = session.get(API, params={"action": "query", "format": "json", "generator": "search",
                                       "gsrsearch": query + " filetype:bitmap",
                                       "gsrnamespace": 6, "gsrlimit": 50, "prop": "imageinfo",
                                       "iiprop": "url|mime|extmetadata|sha1|timestamp",
                                       "iiurlwidth": 1600},
                           headers=UA, timeout=25)
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    found = [item for page in sorted(pages.values(), key=lambda p: p.get("title", ""))
             if (item := candidate(page, evidence))]
    return found


def _decode_image(payload: bytes) -> Image.Image:
    if len(payload) > MAX_BYTES:
        raise ValueError("Archive image exceeds size limit")
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image.verify()
        with Image.open(io.BytesIO(payload)) as image:
            rgb = image.convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Archive image is not decodable") from exc
    if rgb.width < 1280 or rgb.height < 720:
        raise ValueError("Archive image too small for distinct detail shots")
    return rgb


def download(url: str, session: requests.Session,
             cache_dir: Path | None = None, *,
             revision: tuple[str, str] | None = None) -> Image.Image:
    if revision is None:
        cache_dir = None
    key = hashlib.sha256(json.dumps(
        {"schema": 2, "url": url, "revision": revision, "max_bytes": MAX_BYTES},
        sort_keys=True).encode()).hexdigest()
    if cache_dir is not None:
        image_path, meta_path = cache_dir / f"{key}.bin", cache_dir / f"{key}.json"
        if (image_path.is_file() and meta_path.is_file()
                and time.time() - meta_path.stat().st_mtime < IMAGE_CACHE_TTL_SECONDS):
            try:
                payload = image_path.read_bytes()
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if (meta["key"] != key or
                        hashlib.sha256(payload).hexdigest() != meta["sha256"]):
                    raise ValueError("cache checksum mismatch")
                return _decode_image(payload)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"Commons image cache rejected: {type(exc).__name__}")
    response = session.get(url, headers=UA, timeout=35)
    response.raise_for_status()
    rgb = _decode_image(response.content)
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".bin", delete=False) as temporary:
            temp_image = Path(temporary.name)
            temporary.write(response.content)
        try:
            os.replace(temp_image, image_path)
        finally:
            temp_image.unlink(missing_ok=True)
        metadata = {"key": key, "sha256": hashlib.sha256(response.content).hexdigest()}
        with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".json", mode="w",
                                         encoding="utf-8", delete=False) as temporary:
            temp_meta = Path(temporary.name)
            json.dump(metadata, temporary)
        try:
            os.replace(temp_meta, meta_path)
        finally:
            temp_meta.unlink(missing_ok=True)
    return rgb


def distinct_halves(image: Image.Image) -> bool:
    # Reject nearly uniform images whose two crops would only be nominal changes.
    left = image.crop((0, 0, image.width // 2, image.height))
    right = image.crop((image.width // 2, 0, image.width, image.height))
    a = left.resize((64, 36)).convert("L")
    b = right.resize((64, 36)).convert("L")
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] >= 12


def anchor(words: list[dict], index: int) -> str:
    value = str(words[index]["text"])
    if not value or len(value) > 200:
        raise ValueError("Invalid timed word for visual anchor")
    return value


def build(job: Path = WORK, session: requests.Session | None = None) -> dict:
    plan_path = job / "visual_plan.json"
    if plan_path.exists() or plan_path.is_symlink():
        raise ValueError("Visual plan already exists; never replace job visuals")
    script = json.loads((job / "script.json").read_text(encoding="utf-8"))
    timeline = json.loads((job / "timeline.json").read_text(encoding="utf-8"))
    if len(script.get("subtopics", [])) != 8:
        raise ValueError("Expected eight story subtopics")
    entries = {entry["key"]: entry for entry in timeline}
    if set(STORY_KEYS) - entries.keys():
        raise ValueError("Missing story timing")
    client = session or requests.Session()
    with tempfile.TemporaryDirectory(prefix=".licensed-", dir=job) as scratch:
        folder = Path(scratch)
        (folder / "visual_assets").mkdir()
        shutil.copyfile(job / "script.json", folder / "script.json")
        shutil.copyfile(job / "timeline.json", folder / "timeline.json")
        plan = {"schema": 1, "auto_source": "Wikimedia Commons metadata",
                "script_sha256": digest(job / "script.json"),
                "timeline_sha256": digest(job / "timeline.json"), "segments": {}}
        used_urls: set[str] = set()
        used_hashes: set[str] = set()
        for number, key in enumerate(STORY_KEYS):
            entry = entries[key]
            words = entry["words"]
            duration = float(entry["duration"])
            prompt = script["subtopics"][number]["image_prompt_en"]
            evidence = script["subtopics"][number].get("visual_evidence")
            candidates = search(prompt, evidence, client)
            chosen: list[tuple[str, dict, str, int, int]] = []
            for image_url, source, revision in candidates:
                if source["url"] in used_urls:
                    continue
                try:
                    picture = download(
                        image_url, client, cache_dir=IMAGE_CACHE_DIR if session is None else None,
                        revision=revision)
                except (requests.RequestException, ValueError):
                    continue
                if not distinct_halves(picture):
                    continue
                target = folder / "visual_assets" / f"{key}-{len(chosen)}.jpg"
                picture.save(target, "JPEG", quality=90)
                sha = digest(target)
                if sha in used_hashes:
                    target.unlink()
                    continue
                used_urls.add(source["url"])
                used_hashes.add(sha)
                chosen.append((target.relative_to(folder).as_posix(), source, sha,
                               picture.width, picture.height))
                if len(chosen) == 4:
                    break
            if len(chosen) != 4:
                raise ValueError(f"{key}: fewer than four relevant licensed archive images")
            shots = []
            # Four real images and six materially different detail views.
            sequence = [(0, None), (0, "left"), (0, "right"),
                        (1, None), (1, "left"), (1, "right"),
                        (2, None), (2, "left"), (3, None), (3, "right")]
            for index, (which, detail) in enumerate(sequence):
                path, source, sha, width, height = chosen[which]
                target = float(entry["start"]) + index * duration / 10
                tolerance = duration / 25
                possible = [i for i, word in enumerate(words)
                            if abs(float(word["start"]) - target) <= tolerance]
                if index == 0:
                    word_index = 0
                elif possible:
                    word_index = min(possible, key=lambda i: (abs(float(words[i]["start"]) - target), i))
                else:
                    raise ValueError(f"{key}: no word near visual boundary {index}")
                if shots and word_index <= shots[-1]["word_index"]:
                    raise ValueError(f"{key}: no distinct timed word for visual boundary {index}")
                shot = {"id": f"{key}-moment-{index}", "kind": "image" if detail is None else "detail",
                        "word_index": word_index, "asset": path, "sha256": sha, "source": source}
                if detail:
                    shot["crop"] = [0 if detail == "left" else width // 2, 0,
                                    width // 2, height]
                shots.append(shot)
            plan["segments"][key] = shots
        candidate = folder / "visual_plan.json"
        candidate.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        validate(folder, timeline)
        if (job / "visual_assets").exists() or (job / "visual_assets").is_symlink():
            raise ValueError("Job visual assets already exist")
        os.replace(folder / "visual_assets", job / "visual_assets")
        os.link(candidate, plan_path)
    return validate(job, timeline)


if __name__ == "__main__":
    result = build()
    print(f"Licensed visual plan ready: {len(result['shots'])} timed moments")
