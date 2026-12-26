"""Build a job-bound visual plan: licensed Commons photos plus labelled generated scenes.

Photos are used where Commons can prove the subject; generated scenes fill the rest.
No partial plan is published if any segment lacks its images.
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

from config import ARCHIVE_PHOTOS, WORK
import scenes
from visual_plan import AUTO_SOURCE, STORY_KEYS, digest, validate
import visual_query

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "ArabicContentPipeline/1.0 (licensed private documentary; contact: Commons file discussion)"}
MAX_BYTES = 12_000_000
MAX_PHOTOS = 2          # per segment; scenes keep one visual style
SEARCH_ATTEMPTS = 6     # overload is random per request: about 2 in 3 failed on 2026-12-26
SEARCH_BACKOFF = 5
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
    if expected_year is None:
        # An undated object: museum and site photos rarely repeat "<subject> in <place>".
        words = {w for w in re.findall(r"[a-z]+", text)}
        wanted = {w for name in (subject, place) for w in re.findall(r"[a-z]+", name.casefold())
                  if len(w) > 2}
        if not wanted <= words:
            return None
    elif (any(not visual_query.whole(field, subject) or not visual_query.place_match(field, place)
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
    for attempt in range(1, SEARCH_ATTEMPTS + 1):
        payload = _search_once(query, session)
        # Commons reports overload as HTTP 200 with an error body, not as an empty result.
        if "error" not in payload:
            break
        code = str(payload["error"].get("code", "unknown"))[:60]
        print(f"Commons search attempt {attempt}/{SEARCH_ATTEMPTS}: {code}")
        if attempt == SEARCH_ATTEMPTS:
            raise ValueError(f"Commons search unavailable: {code}")
        time.sleep(SEARCH_BACKOFF * attempt)
    pages = payload.get("query", {}).get("pages", {})
    return [item for page in sorted(pages.values(), key=lambda p: p.get("title", ""))
            if (item := candidate(page, evidence))]


def _search_once(query: str, session: requests.Session) -> dict:
    response = session.get(API, params={"action": "query", "format": "json", "generator": "search",
                                       "gsrsearch": query + " filetype:bitmap",
                                       "gsrnamespace": 6, "gsrlimit": 50, "prop": "imageinfo",
                                       "iiprop": "url|mime|extmetadata|sha1|timestamp",
                                       "iiurlwidth": 1600},
                           headers=UA, timeout=25)
    response.raise_for_status()
    return response.json()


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


# Five pictures become eight moments: each full view once, plus three close-ups.
SEQUENCE = ((0, False), (1, False), (1, True), (2, False), (3, False), (3, True),
            (4, False), (0, True))


def photos(sub: dict, client: requests.Session, cache: Path | None,
           used: set[str]) -> list[tuple[Image.Image, dict]]:
    """Up to MAX_PHOTOS proven photos. An unavailable archive is logged, not fatal."""
    try:
        found = search(sub["image_prompt_en"], sub.get("visual_evidence"), client)
    except (requests.RequestException, ValueError) as exc:
        print(f"Commons photos skipped: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    chosen = []
    for image_url, source, revision in found:
        if len(chosen) == MAX_PHOTOS:
            break
        if source["url"] in used:
            continue
        try:
            picture = download(image_url, client, cache_dir=cache, revision=revision)
        except (requests.RequestException, ValueError):
            continue
        if distinct_halves(picture):
            used.add(source["url"])
            chosen.append((picture, source))
    return chosen


def word_at(words: list[dict], target: float, tolerance: float, previous: int) -> int:
    possible = [i for i, word in enumerate(words)
                if i > previous and abs(float(word["start"]) - target) <= tolerance]
    if not possible:
        raise ValueError("No distinct timed word near visual boundary")
    return min(possible, key=lambda i: abs(float(words[i]["start"]) - target))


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
    cache = IMAGE_CACHE_DIR if session is None else None
    used: set[str] = set()
    found = {key: photos(sub, client, cache, used) if ARCHIVE_PHOTOS or session else []
             for key, sub in zip(STORY_KEYS, script["subtopics"])}
    seen = scenes.Seen()
    for key in STORY_KEYS:
        found[key] = [(p, s) for p, s in found[key] if seen.add(p)]
    drawn = scenes.build(job, script, {k: scenes.PER_SEGMENT - len(found[k]) for k in STORY_KEYS}, seen)
    with tempfile.TemporaryDirectory(prefix=".licensed-", dir=job) as scratch:
        folder = Path(scratch)
        (folder / "visual_assets").mkdir()
        shutil.copyfile(job / "script.json", folder / "script.json")
        shutil.copyfile(job / "timeline.json", folder / "timeline.json")
        plan = {"schema": 1, "auto_source": AUTO_SOURCE,
                "script_sha256": digest(job / "script.json"),
                "timeline_sha256": digest(job / "timeline.json"), "segments": {}}
        for key in STORY_KEYS:
            entry = entries[key]
            duration = float(entry["duration"])
            # Open and close on a scene; put photos in the middle as evidence.
            pictures = drawn[key][:1] + found[key] + drawn[key][1:]
            assets = []
            for n, (picture, source) in enumerate(pictures):
                target = folder / "visual_assets" / f"{key}-{n}.jpg"
                picture.save(target, "JPEG", quality=92)
                assets.append((target.relative_to(folder).as_posix(), source, digest(target),
                               picture.width, picture.height))
            shots = []
            previous = -1
            for index, (which, detail) in enumerate(SEQUENCE):
                path, source, sha, width, height = assets[which]
                previous = 0 if index == 0 else word_at(
                    entry["words"], float(entry["start"]) + index * duration / len(SEQUENCE),
                    duration / 25, previous)
                shot = {"id": f"{key}-moment-{index}", "kind": "detail" if detail else "image",
                        "word_index": previous, "asset": path, "sha256": sha, "source": source}
                if detail:
                    w, h = width * 6 // 10, height * 6 // 10
                    shot["crop"] = [(width - w) // 2, (height - h) // 3, w, h]
                shots.append(shot)
            plan["segments"][key] = shots
        candidate_plan = folder / "visual_plan.json"
        candidate_plan.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        validate(folder, timeline)
        if (job / "visual_assets").exists() or (job / "visual_assets").is_symlink():
            raise ValueError("Job visual assets already exist")
        os.replace(folder / "visual_assets", job / "visual_assets")
        os.link(candidate_plan, plan_path)
    total = sum(len(v) for v in found.values())
    print(f"Visuals: {total} archive photos, {len(STORY_KEYS) * scenes.PER_SEGMENT - total} generated scenes")
    return validate(job, timeline)


if __name__ == "__main__":
    result = build()
    print(f"Visual plan ready: {len(result['shots'])} timed moments")
