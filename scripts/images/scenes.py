"""Generated scenes: one saved prompt list per job, one image file per prompt.

To redo a single bad picture, edit its prompt in scenes.json, delete its file in
scenes/ and rerun the visual stage before visual_plan.json exists.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError

from models import ModelError, ask_json, make_images
from prepared_inputs import write_atomic
import formats
from visual_plan import digest

BATCH = 5           # pictures per Codex call, so one call stays well under its timeout
ROUNDS = 3
MIN_DIFFERENCE = 8  # mean grey-level gap (0-255) between 32x18 thumbnails
STYLE = ("cinematic painted illustration, rich oil-paint texture, dramatic natural light, "
         "warm earthy palette, clearly an artwork and never a photograph")

PROMPT = """You are the storyboard artist for an Arabic history video.
Write image prompts in English for each narration segment.

Rules:
- Exactly {n} prompts per segment, in the order the narration tells its events.
- Each prompt is one concrete scene of 12 to 45 words: subject, action, place, period
  details, camera distance. Vary wide views, medium shots, close-ups of hands or objects,
  and maps or landscapes without lettering. No two prompts may show the same picture.
- Be accurate to the period: clothing, buildings, tools and people.
- Never depict prophets, the Companions or other sacred figures. Use landscapes or
  objects for such moments.
- Never ask for text, letters, numbers, captions, flags with writing, or a photograph.
- Do not name a style; it is added later. No gore, no nudity.

Return only JSON: {{"segments": {{"sub0": ["...", "..."], ... "{last}": [...]}}}}

Narration:
{narration}
"""
SACRED = re.compile(r"\b(prophet|muhammad|mohammed|companions? of|sahaba|jesus|moses|abraham)\b", re.I)


class Seen:
    """Rejects a picture that is nearly the same as one already in the video."""

    def __init__(self) -> None:
        self.thumbs: list[Image.Image] = []

    def add(self, picture: Image.Image) -> bool:
        thumb = picture.convert("L").resize((32, 18))
        if any(ImageStat.Stat(ImageChops.difference(thumb, other)).mean[0] < MIN_DIFFERENCE
               for other in self.thumbs):
            return False
        self.thumbs.append(thumb)
        return True


def validate_prompts(value: object, keys: list[str], per_part: int) -> dict[str, list[str]]:
    segments = value.get("segments") if isinstance(value, dict) else None
    if not isinstance(segments, dict) or set(segments) != set(keys):
        raise ValueError(f"Scene prompts need exactly {', '.join(keys)}")
    for key, prompts in segments.items():
        if not isinstance(prompts, list) or len(prompts) != per_part:
            raise ValueError(f"{key}: exactly {per_part} scene prompts required")
        for prompt in prompts:
            if (not isinstance(prompt, str) or not 20 <= len(prompt) <= 450
                    or any(c in prompt for c in "\r\n\x00")):
                raise ValueError(f"{key}: invalid scene prompt")
            if SACRED.search(prompt):
                raise ValueError(f"{key}: scene prompt names a sacred figure")
    return segments


def load_prompts(job: Path, script: dict) -> dict[str, list[str]]:
    path = job / "scenes.json"
    keys = [f"sub{i}" for i in range(len(script["subtopics"]))]
    per_part = formats.of(script).images
    script_sha = digest(job / "script.json")
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("script_sha256") != script_sha:
            raise ValueError("Saved scene prompts belong to a different script")
        return validate_prompts(saved, keys, per_part)
    narration = "\n\n".join(f"{key}: {sub['narration']}"
                            for key, sub in zip(keys, script["subtopics"]))
    request = PROMPT.format(n=per_part, last=keys[-1], narration=narration)
    try:
        segments = validate_prompts(ask_json(request), keys, per_part)
    except ValueError as exc:
        print(f"Scene prompts rejected once: {exc}", file=sys.stderr)
        segments = validate_prompts(ask_json(f"{request}\nThe previous answer failed: {exc}\n"), keys, per_part)
    write_atomic(path, {"script_sha256": script_sha, "style": STYLE, "segments": segments})
    return segments


def open_scene(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as image:
            picture = image.convert("RGB")
    except (OSError, UnidentifiedImageError):
        return None
    return picture if picture.width >= 1280 and picture.height >= 720 else None


def build(job: Path, script: dict, needed: dict[str, int],
          seen: Seen) -> dict[str, list[tuple[Image.Image, dict]]]:
    """Return the needed number of (picture, source) pairs per segment, or raise."""
    segments = load_prompts(job, script)
    folder = job / "scenes"
    folder.mkdir(exist_ok=True)
    ready: dict[tuple[str, int], Image.Image] = {}
    reason = "missing or near-duplicate images"
    for round_number in range(1, ROUNDS + 1):
        for key in needed:
            wanted = [i for i in range(needed[key]) if (key, i) not in ready]
            missing = [i for i in wanted if not (folder / f"{key}-{i}.png").is_file()]
            for start in range(0, len(missing), BATCH):
                batch = missing[start:start + BATCH]
                with tempfile.TemporaryDirectory() as scratch:
                    again = ("" if round_number == 1 else
                             " Use a clearly different composition and camera angle.")
                    try:
                        paths = make_images([segments[key][i] + again for i in batch],
                                            STYLE, Path(scratch))
                    except ModelError as exc:
                        reason = str(exc)
                        print(f"scenes {key} round={round_number} failure={reason}", file=sys.stderr)
                        if reason in ("limit", "auth"):
                            raise
                        continue
                    for i, path in zip(batch, paths):
                        if path is not None:
                            shutil.move(path, folder / f"{key}-{i}.png")
            for i in wanted:
                path = folder / f"{key}-{i}.png"
                picture = open_scene(path) if path.is_file() else None
                if picture is not None and seen.add(picture):
                    ready[key, i] = picture
                else:
                    path.unlink(missing_ok=True)
            print(f"scenes {key}: {sum(k == key for k, _ in ready)}/{needed[key]}", flush=True)
        if len(ready) == sum(needed.values()):
            break
    else:
        raise RuntimeError(f"Only {len(ready)} of {sum(needed.values())} scenes ready: {reason}")
    return {key: [(ready[key, i], {"generated": True, "tool": "ChatGPT image generation (Codex)",
                                   "prompt": segments[key][i],
                                   "claim": "AI-generated illustration, not a historical image"})
                  for i in range(needed[key])] for key in needed}
