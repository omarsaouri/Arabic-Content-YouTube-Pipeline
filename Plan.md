# Fully Automated Arabic-Content YouTube Pipeline — Local Cron + Claude CLI (Complete Build)

> **Current mission override, 22 December 2026:** OMA-2 revision 2 and the
> nightly rules in `AGENTS.md`/`CLAUDE.md` supersede this historical plan's
> account, budget, work-hour, model, reporting and release assumptions. This
> plan remains the stage architecture reference. Do not enable the 02:00 job
> until a full private run and actual-result review pass.

Self-contained build plan. Orchestrated entirely by `cron`/`launchd` on your own machine. Ideation and scripting use the Claude Code CLI against your existing subscription — no LLM API key, no per-token billing. Every other stage (voice, images, video, upload) is fully specified below with working code.

---

## 1. One-time setup (the only human steps, ever)

1. **Claude Code CLI** installed and logged in on the machine that will run cron (`claude` on PATH, `claude auth status` shows logged in). Cron jobs run in a minimal, non-login shell environment, so the pipeline invokes `claude` with an explicit config/home path to make sure it finds your stored credentials (see §7).
2. **YouTube OAuth**: create a Google Cloud project, enable "YouTube Data API v3," create an OAuth 2.0 Client ID (Desktop app type), run the consent flow once (`google-auth-oauthlib`'s `InstalledAppFlow.run_local_server()`), and save the resulting refresh token to `secrets/youtube_token.json`. This is a one-time step per Google account — cannot be avoided (Google requires a human-authorized consent for a new OAuth client), but it never runs again after this.
3. **ffmpeg** installed (`ffmpeg -version` works from a non-interactive shell — check the `PATH` cron uses, see §7).
4. **Fonts**: a bold Arabic-capable font for captions/titles (e.g. "Cairo" or "Tajawal" from Google Fonts, both free/open-license) placed in `assets/fonts/`.

Everything from here on is unattended.

---

## 2. Project layout

```
arabic-content-pipeline/
├── run_pipeline.sh
├── requirements.txt
├── .env                          # local secrets, chmod 600, NOT committed
├── secrets/
│   └── youtube_token.json        # OAuth refresh token, chmod 600
├── assets/
│   ├── fonts/Cairo-Bold.ttf
│   └── bubble_mask.png           # precomputed circular mask (see §5.1)
├── state/
│   └── topics_used.json
├── work/                         # scratch dir, wiped/recreated each run
├── logs/
│   └── YYYY-MM-DD.log
└── scripts/
    ├── generate_idea.py
    ├── generate_script.py
    ├── synthesize_audio.py
    ├── fetch_images.py
    ├── build_grid.py
    ├── build_zoom_clips.py
    ├── build_captions.py
    ├── render_final.py
    └── upload_youtube.py
```

---

## 3. Overall flow

```mermaid
flowchart TD
    subgraph Setup["One-time setup (human)"]
        A1[Install & log in Claude Code CLI]
        A2[YouTube OAuth consent → refresh token]
        A3[Install ffmpeg, fonts]
    end

    subgraph Daily["Daily run — cron, fully unattended"]
        B1[generate_idea.py<br/>Claude CLI picks topic, avoids repeats]
        B2[generate_script.py<br/>Claude CLI writes intro + 8 subtopics + outro JSON]
        B3[synthesize_audio.py<br/>edge-tts: MSA voice + word timestamps per segment]
        B4[fetch_images.py<br/>Pollinations / Wikimedia: 8 bubble images]
        B5[build_grid.py<br/>Pillow: 4x2 bubble grid PNG]
        B6[build_zoom_clips.py<br/>ffmpeg zoompan: per-segment video clips]
        B7[build_captions.py<br/>generate .ass karaoke subtitle file]
        B8[render_final.py<br/>ffmpeg: concat clips + mux audio + burn captions]
        B9[upload_youtube.py<br/>YouTube Data API: publish]
        B10[Update state/topics_used.json]
        B11[Write log / notify on success or failure]

        B1 --> B2 --> B3
        B3 --> B4
        B4 --> B5
        B5 --> B6
        B3 --> B7
        B6 --> B8
        B7 --> B8
        B8 --> B9 --> B10 --> B11
    end

    Setup -.enables.-> Daily
```

---

## 4. Stage 1–2: Idea and script generation via Claude Code CLI

### 4.1 Idea generation

```python
# scripts/generate_idea.py
import json, os, subprocess, pathlib

STATE_FILE = pathlib.Path("state/topics_used.json")
WORK = pathlib.Path("work")
WORK.mkdir(exist_ok=True)

def ask_claude_json(prompt: str) -> dict:
    """Invoke Claude Code CLI headlessly and parse a JSON reply."""
    result = subprocess.run(
        ["claude", "-p", prompt, "--output-format", "json"],
        capture_output=True, text=True, timeout=180, check=True,
        env=os.environ,  # inherit HOME/CLAUDE_CONFIG_DIR set in run_pipeline.sh
    )
    # `claude --output-format json` wraps the run in metadata; the model's
    # final text reply is under the "result" key of the top-level object.
    envelope = json.loads(result.stdout)
    reply_text = envelope["result"]
    return json.loads(reply_text)

NEGATIVE_EXAMPLES = [
    "the Great Pyramid of Giza", "Petra", "Dubai's tallest buildings",
    "Moroccan tagine (in general)", "the Sahara desert (in general)",
    "the Suez Canal (in general)", "Marrakech souks (in general)",
    "the Dead Sea", "Islamic architecture (in general)",
]

CANDIDATE_PROMPT_TMPL = """
You are scouting video topics for an Arabic-language (MSA) YouTube channel
about Arab countries: historical disasters, local dishes, geography,
folklore, architecture, economic history.

Already used — do NOT repeat or closely overlap any of these:
{used}

REJECTION TEST — a topic fails and must not be proposed if it is something a
person would already know just from skimming the first paragraph of that
subject's Wikipedia page, or if it would appear as a "top 10 things to know
about {{country}}" listicle entry. Concretely, none of these (or anything
of similar generality) qualify:
{negatives}

REQUIREMENT — every topic must be anchored to a specific, checkable detail:
a year, a named location, a named person/event, or a specific dish's exact
regional origin story. "Moroccan cuisine" fails this; "the disputed origin
of Rfissa between Fez and Meknes" passes it.

Use web search to find real, lesser-known material before proposing — do not
rely purely on recollection.

Propose 5 CANDIDATE topics across different countries/categories, each
narrow enough to split into exactly 8 sub-topics.

Respond with ONLY raw JSON, no markdown fences:
{{"candidates": [
  {{"country": "...", "topic": "...", "category": "...",
    "specific_anchor": "the year/location/person/event that makes this
                         checkable and non-generic"}},
  ... exactly 5 ...
]}}
"""

CRITIC_PROMPT_TMPL = """
You are a harsh editor for an Arabic (MSA) YouTube channel. Score each
candidate topic below from 0-10 on two axes:

- novelty: would most people who know basic facts about this country
  already know this? 0 = totally common knowledge, 10 = genuinely
  surprising/niche even to an informed local audience.
- watchability: does this have enough concrete, visual, story-driven
  material to sustain 8 distinct sub-topics without padding/repetition?
  0 = thin, 10 = rich.

REJECT (score novelty <= 3) anything resembling: {negatives}

Candidates:
{candidates}

Respond with ONLY raw JSON, no markdown fences:
{{"scored": [
  {{"index": 0, "novelty": 0-10, "watchability": 0-10, "reason": "..."}},
  ...
], "best_index": <int, the single best candidate index>}}
"""

def main():
    history = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {"topics": []}
    used = history["topics"]
    negatives = "; ".join(NEGATIVE_EXAMPLES)

    # Pass 1 — propose 5 candidates, grounded in web search, against an
    # explicit anti-cliché rubric and negative examples.
    candidate_prompt = CANDIDATE_PROMPT_TMPL.format(
        used=json.dumps(used, ensure_ascii=False), negatives=negatives,
    )
    candidates = ask_claude_json(candidate_prompt)["candidates"]

    # Pass 2 — a separate, adversarial pass whose only job is to score and
    # reject. Splitting "generate" from "judge" into different calls avoids
    # the model being lenient on its own output in a single pass.
    critic_prompt = CRITIC_PROMPT_TMPL.format(
        negatives=negatives,
        candidates=json.dumps(candidates, ensure_ascii=False, indent=2),
    )
    verdict = ask_claude_json(critic_prompt)

    scored = {s["index"]: s for s in verdict["scored"]}
    # Hard floor: discard anything the critic still rated as too common,
    # even if the model nominated it as "best" — a belt-and-suspenders check
    # rather than trusting best_index blindly.
    viable = [i for i, s in scored.items() if s["novelty"] >= 6 and s["watchability"] >= 6]
    if not viable:
        raise RuntimeError(
            "No candidate cleared the novelty/watchability bar — rerun rather "
            "than fall back to a weak topic."
        )
    chosen_idx = verdict["best_index"] if verdict["best_index"] in viable else max(
        viable, key=lambda i: scored[i]["novelty"] + scored[i]["watchability"]
    )
    idea = candidates[chosen_idx]
    idea["novelty_score"] = scored[chosen_idx]["novelty"]
    idea["watchability_score"] = scored[chosen_idx]["watchability"]

    (WORK / "idea.json").write_text(json.dumps(idea, ensure_ascii=False, indent=2))
    print(f"Idea selected: {idea['topic']} ({idea['country']}) "
          f"[novelty={idea['novelty_score']}, watchability={idea['watchability_score']}]")

if __name__ == "__main__":
    main()
```

Two design choices worth calling out: the critic pass is a *separate* CLI call rather than asking the generator to self-critique in the same response — models are measurably more lenient grading their own output than a fresh pass with no attachment to the candidates. And the `viable` filter is a hard floor enforced in Python, not just a prompt instruction — if the model's own `best_index` ever slips below the bar (unlikely, but it should be a guarantee, not a request), the code overrides it rather than trusting the model's judgment call unconditionally. If literally nothing clears the bar, the run fails loudly instead of silently publishing a mediocre topic — worth wiring the failure notification in `run_pipeline.sh` (§10) to treat this distinctly from a technical error, since it means "come look at the rubric," not "something broke."

### 4.2 Script generation

```python
# scripts/generate_script.py
import json, pathlib
from generate_idea import ask_claude_json  # reuse the CLI wrapper

WORK = pathlib.Path("work")
idea = json.loads((WORK / "idea.json").read_text())

prompt = f"""
Write a fluent Modern Standard Arabic (الفصحى) narration script for a YouTube
video.

Country: {idea['country']}
Topic: {idea['topic']}

Return ONLY raw JSON in exactly this shape, no markdown fences:
{{
  "video_title": "short catchy Arabic YouTube title, <=70 characters",
  "description": "2-3 sentence Arabic YouTube description",
  "intro": "15-25 second spoken narration (roughly 45-70 Arabic words) that
            sets up the 8 sub-topics without listing them mechanically",
  "subtopics": [
    {{"bubble_title": "2-3 word Arabic label for the on-screen bubble",
      "image_prompt_en": "short English phrase describing the visual for
                           image generation/search, e.g. 'flooded street in
                           Jeddah 2009, aerial photo'",
      "narration": "30-45 second narration segment (roughly 90-130 Arabic
                    words), natural spoken register, vivid but factual"}},
    ... exactly 8 of these, one per sub-topic ...
  ],
  "outro": "10-15 second closing narration (roughly 30-45 Arabic words)"
}}

Use natural spoken MSA, short sentences, no overly literary/written register.
"""
script = ask_claude_json(prompt)
(WORK / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2))
print(f"Script generated: '{script['video_title']}'")
```

`ask_claude_json` is intentionally the single choke point for talking to Claude — both scripts import it rather than duplicating the subprocess call, so retry/error-handling logic only has to live in one place (see §10).

---

## 5. Stage 3: Voiceover + word-level caption timing (edge-tts)

Each of the 10 narration pieces (intro, 8 subtopics, outro) is synthesized separately. This gives two things simultaneously: exact segment durations (needed to know when to zoom into each bubble) and per-word timestamps (needed for karaoke-style captions) — no separate speech-to-text/alignment pass required.

```python
# scripts/synthesize_audio.py
import asyncio, json, pathlib
import edge_tts

WORK = pathlib.Path("work")
AUDIO_DIR = WORK / "audio"
AUDIO_DIR.mkdir(exist_ok=True)

VOICE = "ar-SA-HamedNeural"   # fluent MSA male voice
# Alternative: "ar-SA-ZariyahNeural" (female MSA)

async def synth_segment(text: str, out_path: pathlib.Path) -> list[dict]:
    communicate = edge_tts.Communicate(text, VOICE, rate="+0%")
    words = []
    with open(out_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append({
                    "text": chunk["text"],
                    "start": chunk["offset"] / 1e7,                       # seconds, segment-relative
                    "end": (chunk["offset"] + chunk["duration"]) / 1e7,   # seconds, segment-relative
                })
    return words

async def main():
    script = json.loads((WORK / "script.json").read_text())

    segments = [{"key": "intro", "text": script["intro"]}]
    for i, sub in enumerate(script["subtopics"]):
        segments.append({"key": f"sub{i}", "text": sub["narration"]})
    segments.append({"key": "outro", "text": script["outro"]})

    timeline = []       # absolute timeline entries for downstream stages
    cursor = 0.0        # cumulative seconds elapsed so far
    concat_list = []

    for seg in segments:
        mp3_path = AUDIO_DIR / f"{seg['key']}.mp3"
        words = await synth_segment(seg["text"], mp3_path)

        duration = words[-1]["end"] if words else 0.0
        # Absolute (whole-timeline) word timestamps, for the caption file:
        abs_words = [{"text": w["text"], "start": w["start"] + cursor, "end": w["end"] + cursor}
                     for w in words]

        timeline.append({
            "key": seg["key"],
            "start": cursor,
            "end": cursor + duration,
            "duration": duration,
            "words": abs_words,
        })
        concat_list.append(str(mp3_path.resolve()))
        cursor += duration

    (WORK / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2))

    # ffmpeg concat demuxer file
    concat_txt = WORK / "audio_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in concat_list))
    print(f"Synthesized {len(segments)} segments, total duration {cursor:.1f}s")

if __name__ == "__main__":
    asyncio.run(main())
```

Concatenate into the final voiceover track:

```bash
ffmpeg -y -f concat -safe 0 -i work/audio_concat.txt -c copy work/voiceover.mp3
```

`work/timeline.json` now holds the ground truth for everything downstream: exact `start`/`end` per segment (drives the zoom sequence in §6) and absolute per-word timestamps (drives the captions in §7).

### Timeline shape (example)

```mermaid
flowchart LR
    I["Intro\n0.0s–15.3s\nFull grid, no zoom"] --> S1["Sub-topic 1\n15.3s–52.1s\nZoom → bubble 1"]
    S1 --> S2["Sub-topic 2\n52.1s–89.4s\nZoom → bubble 2"]
    S2 --> S3["..."]
    S3 --> S8["Sub-topic 8\nZoom → bubble 8"]
    S8 --> O["Outro\nFull grid, no zoom"]
```

---

## 6. Stage 4: Sub-topic images

Try a real, factually-grounded photo first (important for the "disasters" category — an AI hallucination of a real event is a real risk); fall back to AI generation only if nothing suitable is found.

```python
# scripts/fetch_images.py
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
```

---

## 7. Stage 5: Video assembly (Pillow + ffmpeg)

### 7.1 Build the static 4×2 grid

Canvas 1920×1080. Bubbles are 320px circles, 4 across × 2 rows, with the sub-topic title in Arabic underneath each.

```python
# scripts/build_grid.py
import json, pathlib
from PIL import Image, ImageDraw, ImageFont, ImageOps

WORK = pathlib.Path("work")
IMG_DIR = WORK / "images"
FONT_PATH = "assets/fonts/Cairo-Bold.ttf"

CANVAS_W, CANVAS_H = 1920, 1080
BUBBLE_D = 320
COLS, ROWS = 4, 2
COL_XS = [280, 760, 1240, 1720 - 40]          # bubble centers, x
ROW_YS = [300, 760]                            # bubble centers, y
TITLE_OFFSET_Y = BUBBLE_D // 2 + 20            # title baseline below bubble center

def circular_bubble(img_path: pathlib.Path, size: int) -> Image.Image:
    im = Image.open(img_path).convert("RGB")
    im = ImageOps.fit(im, (size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size))
    out.paste(im, (0, 0), mask)
    return out

def bubble_center(index: int) -> tuple[int, int]:
    col = index % COLS
    row = index // COLS
    return COL_XS[col], ROW_YS[row]

def main():
    script = json.loads((WORK / "script.json").read_text())
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), (18, 18, 24))  # dark background
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.truetype(FONT_PATH, 40)

    positions = {}
    for i, sub in enumerate(script["subtopics"]):
        cx, cy = bubble_center(i)
        bubble = circular_bubble(IMG_DIR / f"bubble_{i}.jpg", BUBBLE_D)
        canvas.paste(bubble, (cx - BUBBLE_D // 2, cy - BUBBLE_D // 2), bubble)

        text = sub["bubble_title"]
        bbox = draw.textbbox((0, 0), text, font=title_font)
        tw = bbox[2] - bbox[0]
        draw.text((cx - tw / 2, cy + TITLE_OFFSET_Y), text, font=title_font, fill="white")

        positions[i] = {"cx": cx, "cy": cy, "radius": BUBBLE_D // 2}

    canvas.save(WORK / "grid.png")
    (WORK / "bubble_positions.json").write_text(json.dumps(positions, indent=2))
    print("Grid built: work/grid.png")

if __name__ == "__main__":
    main()
```

### 7.2 Build per-segment zoom clips (ffmpeg `zoompan`)

Each subtopic segment gets its own clip: ease into a close-up on its bubble, hold, ease back out. Intro/outro are static (no zoom). Clips are generated at each segment's exact duration (from `timeline.json`), then concatenated — this sidesteps building one giant, error-prone filter graph.

```python
# scripts/build_zoom_clips.py
import json, pathlib, subprocess

WORK = pathlib.Path("work")
CLIPS_DIR = WORK / "clips"
CLIPS_DIR.mkdir(exist_ok=True)

FPS = 30
CANVAS_W, CANVAS_H = 1920, 1080
MAX_ZOOM = 1.9
EASE_FRAMES = 20   # ~0.67s ease in/out at 30fps

def zoompan_expr(cx: int, cy: int) -> tuple[str, str, str]:
    """Return (zoom_expr, x_expr, y_expr) for a zoompan filter that eases
    in to a close-up centered on (cx, cy) in the source image, holds, then
    eases back out. All expressions are functions of `on` (output frame #)
    and reference the total clip length via ffmpeg's `in`/`d` semantics."""
    zoom = (
        f"if(lte(on,{EASE_FRAMES}),1+({MAX_ZOOM}-1)*on/{EASE_FRAMES},"
        f"if(lte(on,in-{EASE_FRAMES}),{MAX_ZOOM},"
        f"{MAX_ZOOM}-({MAX_ZOOM}-1)*(on-(in-{EASE_FRAMES}))/{EASE_FRAMES}))"
    )
    # Keep the target point centered under the crop window at the current zoom.
    x = f"{cx}-(iw/zoom/2)"
    y = f"{cy}-(ih/zoom/2)"
    return zoom, x, y

def build_static_clip(duration: float, key: str):
    out = CLIPS_DIR / f"{key}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(WORK / "grid.png"),
        "-t", f"{duration:.3f}", "-r", str(FPS),
        "-vf", f"scale={CANVAS_W}:{CANVAS_H}",
        "-pix_fmt", "yuv420p", str(out),
    ], check=True, capture_output=True)

def build_zoom_clip(duration: float, key: str, cx: int, cy: int):
    out = CLIPS_DIR / f"{key}.mp4"
    n_frames = max(int(duration * FPS), EASE_FRAMES * 2 + 1)
    zoom, x, y = zoompan_expr(cx, cy)
    vf = (
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={n_frames}:"
        f"s={CANVAS_W}x{CANVAS_H}:fps={FPS}"
    )
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(WORK / "grid.png"),
        "-vf", vf, "-t", f"{duration:.3f}",
        "-pix_fmt", "yuv420p", str(out),
    ], check=True, capture_output=True)

def main():
    timeline = json.loads((WORK / "timeline.json").read_text())
    positions = json.loads((WORK / "bubble_positions.json").read_text())

    clip_order = []
    for entry in timeline:
        key = entry["key"]
        duration = entry["duration"]
        if key.startswith("sub"):
            idx = int(key.replace("sub", ""))
            pos = positions[str(idx)]
            build_zoom_clip(duration, key, pos["cx"], pos["cy"])
        else:  # intro / outro
            build_static_clip(duration, key)
        clip_order.append(str((CLIPS_DIR / f"{key}.mp4").resolve()))

    concat_txt = WORK / "video_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in clip_order))
    print(f"Built {len(clip_order)} clips")

if __name__ == "__main__":
    main()
```

Concatenate the video-only track:

```bash
ffmpeg -y -f concat -safe 0 -i work/video_concat.txt -c copy work/video_timeline.mp4
```

### 7.2.1 Channel greeting, mid-video reminder, comment-CTA outro (TRK-147)

Three small additions layered onto the intro/outro/subtopic scaffolding above, all channel-branding rather than per-topic content:

- **Intro greeting.** `generate_script.py`'s prompt now asks Claude to open the `intro` narration with a brief, warm greeting in the style of a popular YouTube channel intro, naming the channel (`CHANNEL_NAME`, now centralized in `scripts/config.py` and shared with `generate_channel_branding.py` rather than duplicated). No visual change — intro stays on the static full grid like every other intro/outro segment.
- **Mid-video subscribe/like reminder.** A small top-right badge — generated once as a static PNG (`branding/reminder_overlay.png`, Pillow-only, no Pollinations call) by `generate_channel_branding.py` — is composited by `build_zoom_clips.py` onto subtopic #4's clip (`sub3`, the 4th of 8), fading in ~2s into that clip, holding ~3s, then fading out. It's a silent visual only: no new narration, no new timeline segment, no caption changes. Because it's a one-time asset reused every day, the daily pipeline never depends on a network call to show it.
- **Comment-CTA outro.** The old `outro_shape` random toggle (question vs. declarative) is gone. Every outro now unconditionally ends on one simple, concrete question about that video's specific story subject, explicitly inviting the viewer to answer in the comments.

### 7.3 Build the animated karaoke captions (.ass)

Words are grouped into short on-screen lines (~5 words), each word highlighted in sequence as it's spoken — the standard "viral captions" look. Uses the absolute word timestamps from `timeline.json` directly, so it's already synced to the concatenated audio with no further alignment needed.

```python
# scripts/build_captions.py
import json, pathlib

WORK = pathlib.Path("work")
WORDS_PER_LINE = 5

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Cairo,72,&H00FFFFFF,&H0000D7FF,&H00202020,&H80000000,1,0,1,4,2,2,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

def fmt_time(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def build_lines(all_words: list[dict]) -> list[str]:
    lines = []
    for i in range(0, len(all_words), WORDS_PER_LINE):
        chunk = all_words[i:i + WORDS_PER_LINE]
        start, end = chunk[0]["start"], chunk[-1]["end"]

        # \k tag duration = each word's spoken length in centiseconds,
        # secondary colour (&H0000D7FF, an amber highlight) sweeps word by word
        text_parts = []
        for w in chunk:
            k_cs = max(int(round((w["end"] - w["start"]) * 100)), 1)
            text_parts.append(f"{{\\k{k_cs}}}{w['text']}")
        text = r"\N".join([" ".join(text_parts)])  # single wrapped line

        lines.append(
            f"Dialogue: 0,{fmt_time(start)},{fmt_time(end)},Caption,,0,0,0,,{{\\kf1}}{text}"
        )
    return lines

def main():
    timeline = json.loads((WORK / "timeline.json").read_text())
    all_words = [w for entry in timeline for w in entry["words"]]

    ass_content = ASS_HEADER + "\n".join(build_lines(all_words)) + "\n"
    (WORK / "captions.ass").write_text(ass_content, encoding="utf-8")
    print(f"Captions built: {len(all_words)} words across "
          f"{-(-len(all_words)//WORDS_PER_LINE)} lines")

if __name__ == "__main__":
    main()
```

(`\kf` instead of `\k` gives a smoother sweep-fill highlight rather than an instant color-switch per word — swap freely; both are supported by `libass`, which ffmpeg's `subtitles`/`ass` filter uses under the hood.)

### 7.4 Final render — mux everything together

```python
# scripts/render_final.py
import pathlib, subprocess

WORK = pathlib.Path("work")

def main():
    cmd = [
        "ffmpeg", "-y",
        "-i", str(WORK / "video_timeline.mp4"),
        "-i", str(WORK / "voiceover.mp3"),
        "-vf", f"ass={WORK / 'captions.ass'}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(WORK / "final_video.mp4"),
    ]
    subprocess.run(cmd, check=True)
    print("Final video rendered: work/final_video.mp4")

if __name__ == "__main__":
    main()
```

The first frame of `final_video.mp4` is the full bubble grid, which YouTube uses as the default thumbnail if none is supplied — satisfying "no separate thumbnail needed" automatically. If you want to guarantee a specific frame is picked, extract it explicitly and pass it as `--thumbnail` in the next stage (YouTube's API also supports a dedicated `thumbnails.set` call using the same frame, if you'd rather be explicit than rely on the default).

---

## 8. Stage 6: Publishing to YouTube

Quota check: `videos.insert` costs 1,600 of the 10,000 free daily units — one upload/day uses ~16%, comfortably inside the free quota.

```python
# scripts/upload_youtube.py
import json, pathlib
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

WORK = pathlib.Path("work")
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")

def get_credentials() -> Credentials:
    data = json.loads(TOKEN_PATH.read_text())
    creds = Credentials(
        token=None,
        refresh_token=data["refresh_token"],
        client_id=data["client_id"],
        client_secret=data["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    creds.refresh(Request())  # mint a fresh access token from the stored refresh token
    return creds

def main():
    script = json.loads((WORK / "script.json").read_text())
    idea = json.loads((WORK / "idea.json").read_text())

    youtube = build("youtube", "v3", credentials=get_credentials())

    body = {
        "snippet": {
            "title": script["video_title"],
            "description": script["description"],
            "tags": [idea["country"], idea["category"], "الوطن العربي", "MSA"],
            "categoryId": "27",  # Education
        },
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(WORK / "final_video.mp4"), chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Upload progress: {int(status.progress() * 100)}%")

    print(f"Uploaded: https://youtu.be/{response['id']}")
    (WORK / "upload_result.json").write_text(json.dumps(response, indent=2))

if __name__ == "__main__":
    main()
```

---

## 9. Stage 7: State tracking (avoid topic repeats)

```python
# appended at the end of run_pipeline.sh's Python steps, or as its own
# scripts/update_state.py
import json, pathlib

WORK = pathlib.Path("work")
STATE = pathlib.Path("state/topics_used.json")

idea = json.loads((WORK / "idea.json").read_text())
history = json.loads(STATE.read_text()) if STATE.exists() else {"topics": []}
history["topics"].append(idea["topic"])
STATE.write_text(json.dumps(history, ensure_ascii=False, indent=2))
```

Purely local — no git push needed (unlike a cloud-orchestrated version, there's no separate machine to sync state to). Still worth keeping the whole project under git for rollback/version history; just commit manually when you touch the code.

---

## 10. Orchestration: `run_pipeline.sh`

Cron runs in a minimal, non-interactive shell — `PATH`, `HOME`, and other environment variables you take for granted interactively often aren't set. The wrapper script fixes this explicitly, cleans the scratch directory between runs, runs every stage at low OS priority, and logs everything.

```bash
#!/usr/bin/env bash
# run_pipeline.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# --- Explicit environment (cron doesn't source your shell rc files) ---
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export HOME="/home/$(whoami)"
set -a; source .env; set +a   # loads GEMINI_* is NOT needed here — no key required;
                               # .env instead holds e.g. NTFY_WEBHOOK_URL, VOICE override, etc.

DATE_TAG="$(date +%F)"
LOG="logs/${DATE_TAG}.log"
mkdir -p logs state work

# Fresh scratch space each run
rm -rf work && mkdir -p work

run_step() {
    echo "--- $(date '+%T') START: $1 ---" >> "$LOG"
    nice -n 19 ionice -c3 python3 "scripts/$1" >> "$LOG" 2>&1
    echo "--- $(date '+%T') DONE: $1 ---" >> "$LOG"
}

{
    echo "=== Pipeline run: $(date) ==="
    run_step generate_idea.py
    run_step generate_script.py
    run_step synthesize_audio.py
    ffmpeg -y -f concat -safe 0 -i work/audio_concat.txt -c copy work/voiceover.mp3 >> "$LOG" 2>&1
    run_step fetch_images.py
    run_step build_grid.py
    run_step build_zoom_clips.py
    ffmpeg -y -f concat -safe 0 -i work/video_concat.txt -c copy work/video_timeline.mp4 >> "$LOG" 2>&1
    run_step build_captions.py
    run_step render_final.py
    run_step upload_youtube.py
    run_step update_state.py
    echo "=== SUCCESS: $(date) ==="
} >> "$LOG" 2>&1

if [ $? -ne 0 ]; then
    echo "=== FAILURE: $(date) ===" >> "$LOG"
    curl -s -X POST "${NTFY_WEBHOOK_URL:-}" \
         -d "Content pipeline failed on $(hostname) — see $LOG" || true
    exit 1
else
    curl -s -X POST "${NTFY_WEBHOOK_URL:-}" \
         -d "Content pipeline succeeded: $(cat work/upload_result.json | python3 -c 'import json,sys;print(json.load(sys.stdin).get("id",""))' 2>/dev/null)" || true
fi
```

Make it executable: `chmod +x run_pipeline.sh`.

### `.env` (chmod 600, never committed)

```
NTFY_WEBHOOK_URL=https://ntfy.sh/your-private-topic-name
```

(`ntfy.sh` is a free push-notification service — publish to a private topic name and subscribe to it on your phone; no signup required. Any other free webhook/notification mechanism works equally well.)

### `requirements.txt`

```
edge-tts>=6.1
Pillow>=10.0
requests>=2.31
google-api-python-client>=2.100
google-auth>=2.23
google-auth-oauthlib>=1.1
```

(No Gemini/Anthropic SDK needed — the Claude Code CLI is invoked as an external binary via `subprocess`, not a Python library.)

---

## 11. Scheduling

### Linux — crontab

```
# m h  dom mon dow   command
0  3   *   *   *     /path/to/arabic-content-pipeline/run_pipeline.sh
```

### macOS — prefer `launchd` over cron

macOS cron does not fire while the machine is asleep, and `launchd` handles wake-and-catch-up more gracefully.

```xml
<!-- ~/Library/LaunchAgents/com.user.contentpipeline.plist -->
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
    <key>Label</key><string>com.user.contentpipeline</string>
    <key>ProgramArguments</key>
    <array>
        <string>/path/to/arabic-content-pipeline/run_pipeline.sh</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key><integer>9</integer>
        <key>Minute</key><integer>0</integer>
    </dict>
    <key>StandardOutPath</key><string>/path/to/arabic-content-pipeline/logs/launchd.out</string>
    <key>StandardErrorPath</key><string>/path/to/arabic-content-pipeline/logs/launchd.err</string>
</dict>
</plist>
```

Load with `launchctl load ~/Library/LaunchAgents/com.user.contentpipeline.plist`. If the Mac is asleep at 9:00, `launchd` runs the job as soon as it wakes (unlike bare cron, which just skips the missed run).

### Windows — Task Scheduler

Create a Basic Task, Trigger = Daily at your chosen time, Action = "Start a program" pointing at `wsl.exe run_pipeline.sh` (if using WSL) or a `.bat` wrapper calling the equivalent PowerShell/Python steps directly.

---

## 12. Error handling & resilience

- **Claude CLI transient failures**: wrap `ask_claude_json` with a small retry loop (2–3 attempts, short backoff) — headless CLI calls can occasionally hit network hiccups just like any API call.
- **`edge-tts` service changes**: it's an unofficial client for Microsoft's consumer TTS endpoint; pin the version in `requirements.txt` and keep `gTTS` as a documented (lower-quality) manual fallback in case the service changes shape.
- **Partial-run cleanup**: `run_pipeline.sh` wipes `work/` at the start of every run, so a failed run never leaves stale files for the next day to accidentally reuse.
- **YouTube token expiry**: refresh tokens don't expire from mere age (only from revocation or 6+ months of total inactivity), but if `creds.refresh()` ever fails, the failure notification (§10) is your signal to redo the one-time OAuth consent.
- **Missed runs**: if the machine is off/asleep at the scheduled time under plain cron, that day is simply skipped — `launchd`'s wake-and-catch-up (macOS) or `anacron` (Linux, if installed) mitigates this if it matters to you.

---

## 13. Resource footprint on your machine

- Two `claude -p` CLI calls/day — seconds of wall time, negligible CPU.
- `edge-tts` synthesis — network-bound, negligible CPU.
- Image fetch — network-bound, negligible CPU.
- ffmpeg zoompan + final render — the real cost, roughly 1–3 minutes of near-full single-core CPU for a 5–8 minute 1080p video; `nice -n 19`/`ionice -c3` keep it from starving anything you're doing interactively, and scheduling it at an off-hours time means in practice you likely won't notice it ran at all.

---

## 14. Testing before you trust the cron

Run `./run_pipeline.sh` manually first (with `upload_youtube.py`'s `privacyStatus` temporarily set to `"private"` or `"unlisted"` so a test run doesn't go live), inspect `work/final_video.mp4` and `logs/<today>.log`, then flip scheduling on once you're satisfied with the output quality — grid layout, zoom feel, caption timing, and voice all warrant a manual look before the first real automated publish.
