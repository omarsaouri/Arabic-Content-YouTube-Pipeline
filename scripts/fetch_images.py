"""Stage 4 — one image per sub-topic: real photo from Wikimedia first, AI generation as fallback."""
import io
import json
import pathlib
import sys
import time
import urllib.parse

import requests
import truststore
from PIL import Image, UnidentifiedImageError

from config import POLLINATIONS_MIN_INTERVAL

# Trust the OS certificate store: this machine sits behind a TLS-intercepting
# corporate proxy whose root CA is in the Windows store but not in certifi.
truststore.inject_into_ssl()

WORK = pathlib.Path("work")
IMG_DIR = WORK / "images"

MIN_PIXELS = 400             # below this the bubble is mush once zoomed to 1.9x
ATTEMPTS = 3                 # bounded retries, per source
# Wikimedia asks for a descriptive UA; anonymous requests get throttled or blocked.
UA = {"User-Agent": "arabic-content-pipeline/1.0 (personal YouTube automation)"}


def _save_if_image(content: bytes, out_path: pathlib.Path) -> bool:
    """Only accept something Pillow can actually open and that is big enough to zoom into.
    Wikimedia's namespace-6 search happily returns SVGs, PDFs and audio files."""
    try:
        Image.open(io.BytesIO(content)).verify()
        im = Image.open(io.BytesIO(content))
    except (UnidentifiedImageError, OSError):
        return False
    if min(im.size) < MIN_PIXELS:
        return False
    im.convert("RGB").save(out_path, "JPEG", quality=90)
    return True


def try_wikimedia(query: str, out_path: pathlib.Path) -> bool:
    """Search Wikimedia Commons (free, keyless, CC-licensed) for a real photo."""
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 5,
        "prop": "imageinfo", "iiprop": "url|mime", "iiurlwidth": 900,
    }
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php",
                         params=params, headers=UA, timeout=20)
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", {})
    except (requests.RequestException, ValueError) as exc:
        print(f"  wikimedia search failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False

    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        if not str(info.get("mime", "")).startswith("image/"):
            continue
        img_url = info.get("thumburl") or info.get("url")
        if not img_url:
            continue
        try:
            img = requests.get(img_url, headers=UA, timeout=30)
            img.raise_for_status()
        except requests.RequestException as exc:
            print(f"  wikimedia download failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        if _save_if_image(img.content, out_path):
            return True
    return False


_last_pollinations_call = 0.0


def pollinations_wait() -> None:
    """Block until POLLINATIONS_MIN_INTERVAL has passed since the last request, so every
    attempt (including retries) stays under the free tier's per-IP rate limit."""
    global _last_pollinations_call
    delay = _last_pollinations_call + POLLINATIONS_MIN_INTERVAL - time.monotonic()
    if delay > 0:
        print(f"  pollinations: waiting {delay:.0f}s (free-tier rate limit)", file=sys.stderr)
        time.sleep(delay)
    _last_pollinations_call = time.monotonic()


def gen_pollinations(prompt: str, out_path: pathlib.Path, seed: int) -> None:
    """Fallback image generation. Raises if it cannot produce a usable image —
    a missing bubble fails the run rather than shipping as a placeholder."""
    url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
           f"?width=800&height=800&seed={seed}&nologo=true")
    for attempt in range(1, ATTEMPTS + 1):
        pollinations_wait()
        try:
            r = requests.get(url, headers=UA, timeout=120)
            r.raise_for_status()
            if _save_if_image(r.content, out_path):
                return
            raise RuntimeError("pollinations returned a non-image or undersized payload "
                               f"({len(r.content)} bytes)")
        except (requests.RequestException, RuntimeError) as exc:
            print(f"  pollinations failed (attempt {attempt}/{ATTEMPTS}): "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
    raise RuntimeError(f"could not obtain an image for {out_path.name} from either source")


def main() -> None:
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    script = json.loads((WORK / "script.json").read_text(encoding="utf-8"))
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))

    sources = []
    for i, sub in enumerate(script["subtopics"]):
        out_path = IMG_DIR / f"bubble_{i}.jpg"
        found = try_wikimedia(f"{sub['image_prompt_en']} {idea['country']}", out_path)
        if not found:
            gen_pollinations(f"{sub['image_prompt_en']}, {idea['country']}", out_path, seed=1000 + i)
        sources.append("wikimedia" if found else "pollinations")
        print(f"bubble {i}: {sources[-1]} -> {out_path.name}")

    print(f"Fetched {len(sources)} images "
          f"({sources.count('wikimedia')} real photos, {sources.count('pollinations')} generated)")


def _self_check() -> None:
    """ponytail: the accept/reject filter is the only real logic here."""
    import tempfile
    tmp = pathlib.Path(tempfile.mkdtemp())
    buf = io.BytesIO()
    Image.new("RGB", (800, 800), (10, 20, 30)).save(buf, "PNG")
    assert _save_if_image(buf.getvalue(), tmp / "ok.jpg") and (tmp / "ok.jpg").exists()

    small = io.BytesIO()
    Image.new("RGB", (100, 100)).save(small, "PNG")
    assert not _save_if_image(small.getvalue(), tmp / "small.jpg")           # too small to zoom
    assert not _save_if_image(b'<svg xmlns="http://www.w3.org/2000/svg"/>', tmp / "x.jpg")  # SVG
    assert not _save_if_image(b"", tmp / "empty.jpg")                        # empty body
    print("fetch_images self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
