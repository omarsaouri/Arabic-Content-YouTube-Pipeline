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
UA = {"User-Agent": "arabic-content-pipeline/1.0 (personal YouTube automation)"}

WIKI_TOP_N = 20
YT_MAX_RESULTS = 15
YT_REGIONS = ["EG", "SA", "AE", "MA", "JO"]

NOISE_PREFIXES = ("Special:", "خاص:", "Portal:", "بوابة:", "Wikipedia:", "ويكيبيديا:")
NOISE_EXACT = {"Main_Page", "الصفحة_الرئيسية"}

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


def _is_noise(title: str) -> bool:
    return title in NOISE_EXACT or title.startswith(NOISE_PREFIXES)


def _is_noisy_category(category_id: str) -> bool:
    return category_id in YT_NOISE_CATEGORY_IDS


def fetch_wikimedia_trending() -> tuple[list[dict], bool]:
    """Top Arabic Wikipedia articles from yesterday (today isn't aggregated yet)."""
    for attempt in range(1, ATTEMPTS + 1):
        # At 02:00 yesterday is often not published yet, so retries use the day before.
        day = datetime.date.today() - datetime.timedelta(days=min(attempt, 2))
        url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/top/ar.wikipedia.org/"
               f"all-access/{day:%Y/%m/%d}")
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            articles = r.json()["items"][0]["articles"]
            break
        except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
            print(f"  wikimedia trending failed (attempt {attempt}/{ATTEMPTS}): "
                  f"{type(exc).__name__}", file=sys.stderr)
            if attempt < ATTEMPTS:
                time.sleep(BACKOFF * attempt)
    else:
        print("TRENDING: wikimedia source exhausted retries, yielding nothing", file=sys.stderr)
        return [], False

    out = []
    for a in articles:
        title = a.get("article", "")
        if not title or _is_noise(title):
            continue
        out.append({"title": title.replace("_", " "), "source": "wikimedia"})
        if len(out) >= WIKI_TOP_N:
            break
    return out, bool(out)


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
    wiki_items, wiki_complete = fetch_wikimedia_trending()
    try:
        yt_items, yt_complete = fetch_youtube_trending()
    except Exception as exc:
        # Never let an OAuth error dump its payload to the stage log.
        print(f"TRENDING: YouTube unavailable ({type(exc).__name__})", file=sys.stderr)
        yt_items, yt_complete = [], False
    trending = wiki_items + yt_items

    if not trending:
        print("TRENDING: both sources yielded nothing — proceeding with empty trending.json "
              "(advisory only, not a pipeline failure)", file=sys.stderr)

    (WORK / "trending.json").write_text(
        json.dumps(trending, ensure_ascii=False, indent=2), encoding="utf-8")
    if cache_path is not None and trending and wiki_complete and yt_complete:
        try:
            _save_trends(cache_path, trending)
        except OSError as exc:
            print(f"TRENDING: cache write skipped: {type(exc).__name__}", file=sys.stderr)
    print(f"Trending fetched: {len(wiki_items)} wikimedia, {len(yt_items)} youtube "
          f"({len(trending)} total) -> {WORK}/trending.json")


def _self_check() -> None:
    """ponytail: exercise the noise filter and output shape without hitting the network."""
    assert _is_noise("Main_Page")
    assert _is_noise("الصفحة_الرئيسية")
    assert _is_noise("Special:Search")
    assert _is_noise("خاص:بحث")
    assert _is_noise("Portal:Sports")
    assert _is_noise("بوابة:رياضة")
    assert _is_noise("Wikipedia:About")
    assert _is_noise("ويكيبيديا:عن")
    assert not _is_noise("جامعة_القاهرة")

    assert _is_noisy_category("10")  # Music
    assert _is_noisy_category("20")  # Gaming
    assert not _is_noisy_category("25")  # News & Politics
    assert not _is_noisy_category("27")  # Education
    assert not _is_noisy_category("")  # missing categoryId — don't over-filter

    fake_articles = [
        {"article": "Main_Page"},
        {"article": "Special:Search"},
        {"article": "جامعة_القاهرة"},
        {"article": "أحمد_زويل"},
    ]
    filtered = []
    for a in fake_articles:
        title = a["article"]
        if not title or _is_noise(title):
            continue
        filtered.append({"title": title.replace("_", " "), "source": "wikimedia"})
    assert filtered == [
        {"title": "جامعة القاهرة", "source": "wikimedia"},
        {"title": "أحمد زويل", "source": "wikimedia"},
    ], filtered
    for item in filtered:
        assert set(item) == {"title", "source"}
        assert item["source"] in {"wikimedia", "youtube"}

    print("fetch_trending self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
