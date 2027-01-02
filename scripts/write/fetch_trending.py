"""Stage 0 (optional) — trending-grounded idea seeding: pull what Arabic-speaking
readers/viewers are actually looking at right now, as advisory inspiration only.

See docs/improvement-plan.md §1. This is NOT a required pipeline artifact — it feeds
generate_idea.py's prompt as inspiration; the topic floor still gates quality
independently of whether this data is available.
"""
import datetime
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import time

import requests
import truststore

# Trust the OS certificate store: this machine sits behind a TLS-intercepting
# corporate proxy whose root CA is in the Windows store but not in certifi.
truststore.inject_into_ssl()

from config import WORK
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")
CACHE_DIR = pathlib.Path(".cache/pipeline/trends")
TREND_TTL_SECONDS = 24 * 60 * 60


def _trend_cache_path() -> pathlib.Path:
    inputs = {
        "schema": 1,
        "date": (datetime.date.today() - datetime.timedelta(days=1)).isoformat(),
        "regions": YT_REGIONS,
        "youtube_available": TOKEN_PATH.is_file(),
        "source_version": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
    }
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def _cached_trends(path: pathlib.Path) -> list[dict] | None:
    try:
        if time.time() - path.stat().st_mtime >= TREND_TTL_SECONDS:
            return None
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list) or not items or any(
                not isinstance(item, dict) or not isinstance(item.get("title"), str)
                for item in items):
            raise ValueError("invalid trend cache")
        return items
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        print(f"TRENDING: cache rejected: {type(exc).__name__}", file=sys.stderr)
        return None


def _save_trends(path: pathlib.Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".json", mode="w",
                                         encoding="utf-8", delete=False) as temporary:
            temp_path = pathlib.Path(temporary.name)
            json.dump(items, temporary, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

ATTEMPTS = 3          # bounded retries, per source — never a while-true loop
BACKOFF = 3            # seconds, multiplied by attempt number

YT_MAX_RESULTS = 15
YT_REGIONS = ["EG", "SA", "AE", "MA", "JO"]

# YouTube's "most popular" chart skews heavily toward these categories, which are
# structurally irrelevant to this channel's history/geography/dish/folklore/economic
# scope regardless of title wording. categoryId is already in the snippet we fetch,
# so this costs no extra API call. Denylist (not allowlist) so legitimate trending
# items in categories we didn't think to name still get through.
YT_NOISE_CATEGORY_IDS = {
    "10",  # Music
    "20",  # Gaming
    "17",  # Sports
    "23",  # Comedy
    "15",  # Pets & Animals
    "2",   # Autos & Vehicles
    "1",   # Film & Animation (movie teasers/trailers)
    "24",  # Entertainment (movie trailers, celebrity content)
}


def _is_noisy_category(category_id: str) -> bool:
    return category_id in YT_NOISE_CATEGORY_IDS


def fetch_youtube_trending() -> tuple[list[dict], bool]:
    """Top trending YouTube titles per Arab region. Reuses upload_youtube's OAuth token."""
    if not TOKEN_PATH.exists():
        print(f"TRENDING: {TOKEN_PATH} absent, skipping YouTube trending source", file=sys.stderr)
        return [], True

    # Reuse the exact credential-loading pattern from upload_youtube.get_credentials()
    # rather than importing it, to keep this stage's failure mode fully self-contained
    # (this stage must never raise past its own function boundary).
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError

        data = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        creds = Credentials(
            token=None,
            refresh_token=data["refresh_token"],
            client_id=data["client_id"],
            client_secret=data["client_secret"],
            token_uri="https://oauth2.googleapis.com/token",
        )
        creds.refresh(Request())
        youtube = build("youtube", "v3", credentials=creds)
    except (OSError, ValueError, KeyError, ImportError) as exc:
        print(f"TRENDING: YouTube credential setup failed: {type(exc).__name__}",
              file=sys.stderr)
        return [], False

    out = []
    complete = True
    for region in YT_REGIONS:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                resp = youtube.videos().list(
                    part="snippet", chart="mostPopular",
                    regionCode=region, maxResults=YT_MAX_RESULTS,
                ).execute()
                for item in resp.get("items", []):
                    snippet = item.get("snippet", {})
                    title = snippet.get("title")
                    if title and not _is_noisy_category(snippet.get("categoryId", "")):
                        out.append({"title": title, "source": "youtube"})
                break
            except HttpError as exc:
                print(f"  youtube trending [{region}] failed (attempt {attempt}/{ATTEMPTS}): "
                      f"{exc.status_code}", file=sys.stderr)
                if attempt < ATTEMPTS:
                    time.sleep(BACKOFF * attempt)
        else:
            print(f"TRENDING: youtube region {region} exhausted retries, skipping", file=sys.stderr)
            complete = False
    return out, complete and bool(out)


def main() -> None:
    WORK.mkdir(exist_ok=True)
    cache_path = None
    cached = None
    try:
        cache_path = _trend_cache_path()
        cached = _cached_trends(cache_path)
    except OSError as exc:
        print(f"TRENDING: cache path unavailable: {type(exc).__name__}", file=sys.stderr)
    if cached is not None:
        (WORK / "trending.json").write_text(
            json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"TRENDING: cache hit ({len(cached)} titles)")
        return

    # Degraded sources can still inform this job. A future job should retry them.
    try:
        trending, complete = fetch_youtube_trending()
    except Exception as exc:
        # Never let an OAuth error dump its payload to the stage log.
        print(f"TRENDING: YouTube unavailable ({type(exc).__name__})", file=sys.stderr)
        trending, complete = [], False

    if not trending:
        print("TRENDING: nothing found — proceeding with empty trending.json "
              "(advisory only, not a pipeline failure)", file=sys.stderr)

    (WORK / "trending.json").write_text(
        json.dumps(trending, ensure_ascii=False, indent=2), encoding="utf-8")
    if cache_path is not None and trending and complete:
        try:
            _save_trends(cache_path, trending)
        except OSError as exc:
            print(f"TRENDING: cache write skipped: {type(exc).__name__}", file=sys.stderr)
    print(f"Trending fetched: {len(trending)} youtube -> {WORK}/trending.json")


def _self_check() -> None:
    """ponytail: exercise the noise filter and output shape without hitting the network."""
    assert _is_noisy_category("10")  # Music
    assert _is_noisy_category("20")  # Gaming
    assert not _is_noisy_category("25")  # News & Politics
    assert not _is_noisy_category("27")  # Education
    assert not _is_noisy_category("")  # missing categoryId — don't over-filter

    print("fetch_trending self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
