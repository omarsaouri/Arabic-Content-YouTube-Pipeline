import json, pathlib, urllib.parse, requests

WORK = pathlib.Path("work")
IMG_DIR = WORK / "images"
IMG_DIR.mkdir(exist_ok=True)

def try_wikimedia(query: str, out_path: pathlib.Path) -> bool:
    """Search Wikimedia Commons (free, keyless, CC-licensed) for a real photo."""
    search_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": query, "gsrnamespace": 6, "gsrlimit": 1,
        "prop": "imageinfo", "iiprop": "url", "iiurlwidth": 900,
    }
    r = requests.get(search_url, params=params, timeout=20)
    pages = r.json().get("query", {}).get("pages", {})
    if not pages:
        return False
    page = next(iter(pages.values()))
    img_url = page.get("imageinfo", [{}])[0].get("thumburl") or page.get("imageinfo", [{}])[0].get("url")
    if not img_url:
        return False
    img = requests.get(img_url, timeout=30)
    out_path.write_bytes(img.content)
    return True

def gen_pollinations(prompt: str, out_path: pathlib.Path, seed: int):
    url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
           f"?width=800&height=800&seed={seed}&nologo=true")
    r = requests.get(url, timeout=60)
    out_path.write_bytes(r.content)

def main():
    script = json.loads((WORK / "script.json").read_text())
    idea = json.loads((WORK / "idea.json").read_text())

    for i, sub in enumerate(script["subtopics"]):
        out_path = IMG_DIR / f"bubble_{i}.jpg"
        query = f"{sub['image_prompt_en']} {idea['country']}"
        found = try_wikimedia(query, out_path)
        if not found:
            gen_pollinations(sub["image_prompt_en"], out_path, seed=1000 + i)
        print(f"bubble {i}: {'wikimedia' if found else 'pollinations'} → {out_path.name}")

if __name__ == "__main__":
    main()
