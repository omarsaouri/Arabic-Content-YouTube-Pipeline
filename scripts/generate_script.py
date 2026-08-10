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
