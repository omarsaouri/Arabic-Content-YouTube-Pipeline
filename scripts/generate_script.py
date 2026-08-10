"""Stage 2 — write the MSA narration script via the Claude Code CLI."""
import json
import pathlib
import sys

from generate_idea import ask_claude_json  # single choke point for Claude calls

WORK = pathlib.Path("work")
N_SUBTOPICS = 8
TITLE_MAX_CHARS = 70

PROMPT_TMPL = """
Write a fluent Modern Standard Arabic (الفصحى) narration script for a YouTube
video.

Country: {country}
Topic: {topic}
Specific anchor: {anchor}

Return ONLY raw JSON in exactly this shape, no markdown fences:
{{
  "video_title": "short catchy Arabic YouTube title, <={title_max} characters",
  "description": "2-3 sentence Arabic YouTube description",
  "intro": "15-25 second spoken narration (roughly 45-70 Arabic words) that
            sets up the {n} sub-topics without listing them mechanically",
  "subtopics": [
    {{"bubble_title": "2-3 word Arabic label for the on-screen bubble",
      "image_prompt_en": "short English phrase describing the visual for
                           image generation/search, e.g. 'flooded street in
                           Jeddah 2009, aerial photo'",
      "narration": "30-45 second narration segment (roughly 90-130 Arabic
                    words), natural spoken register, vivid but factual"}},
    ... exactly {n} of these, one per sub-topic ...
  ],
  "outro": "10-15 second closing narration (roughly 30-45 Arabic words)"
}}

Use natural spoken MSA, short sentences, no overly literary/written register.
Keep every bubble_title under 18 characters so it fits under the on-screen bubble.
"""

SUBTOPIC_KEYS = ("bubble_title", "image_prompt_en", "narration")
TOP_KEYS = ("video_title", "description", "intro", "subtopics", "outro")


def validate_script(script: object) -> dict:
    """Raise clearly here rather than letting malformed data reach the TTS/grid stages."""
    if not isinstance(script, dict):
        raise ValueError(f"expected a JSON object, got {type(script).__name__}")

    for key in TOP_KEYS:
        if not script.get(key):
            raise ValueError(f"script is missing a non-empty '{key}'")

    subs = script["subtopics"]
    if not isinstance(subs, list) or len(subs) != N_SUBTOPICS:
        raise ValueError(f"expected exactly {N_SUBTOPICS} subtopics, got "
                         f"{len(subs) if isinstance(subs, list) else type(subs).__name__}")
    for i, sub in enumerate(subs):
        for key in SUBTOPIC_KEYS:
            if not isinstance(sub, dict) or not str(sub.get(key, "")).strip():
                raise ValueError(f"subtopic {i} is missing a non-empty '{key}'")

    # Over-long titles are rejected by the YouTube API, so catch it before the upload stage.
    if len(script["video_title"]) > TITLE_MAX_CHARS:
        raise ValueError(f"video_title is {len(script['video_title'])} chars, "
                         f"max {TITLE_MAX_CHARS}: {script['video_title']!r}")
    return script


def main() -> None:
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))
    prompt = PROMPT_TMPL.format(
        country=idea["country"], topic=idea["topic"],
        anchor=idea.get("specific_anchor", ""), n=N_SUBTOPICS, title_max=TITLE_MAX_CHARS,
    )
    script = validate_script(ask_claude_json(prompt))

    (WORK / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    words = sum(len(s["narration"].split()) for s in script["subtopics"])
    print(f"Script generated: '{script['video_title']}' "
          f"({N_SUBTOPICS} subtopics, ~{words} narration words)")


def _self_check() -> None:
    """ponytail: the schema check is the only logic here worth a test."""
    good = {
        "video_title": "عنوان", "description": "وصف", "intro": "مقدمة", "outro": "خاتمة",
        "subtopics": [{"bubble_title": f"ب{i}", "image_prompt_en": "x", "narration": "ن"}
                      for i in range(N_SUBTOPICS)],
    }
    assert validate_script(json.loads(json.dumps(good)))
    for mutate, why in [
        (lambda s: s.pop("intro"), "missing intro"),
        (lambda s: s["subtopics"].pop(), "7 subtopics"),
        (lambda s: s["subtopics"][3].update(narration="  "), "blank narration"),
        (lambda s: s.update(video_title="ط" * (TITLE_MAX_CHARS + 1)), "over-long title"),
    ]:
        bad = json.loads(json.dumps(good))
        mutate(bad)
        try:
            validate_script(bad)
            raise AssertionError(f"expected ValueError for {why}")
        except ValueError:
            pass
    print("generate_script self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
