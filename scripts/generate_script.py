"""Stage 2 — write the MSA narration script via the subscription CLI."""
import json
import pathlib
import random
import re
import statistics
import sys

from config import CHANNEL_NAME
from models import ask_json
import visual_query

from config import WORK
N_SUBTOPICS = 8
TITLE_MAX_CHARS = 70

# §3(a) burstiness proxy: stddev of per-sentence word counts within a segment.
# Conservative/low on purpose — this heuristic is tuned empirically from real output,
# and a low floor should only catch pathologically uniform (every-sentence-same-length)
# generations, not flag normal writing as a false positive. Raise it once real scripts
# show it's not catching anything.
BURSTINESS_MIN_STDDEV = 1.5
SENTENCE_SPLIT_RE = re.compile(r"[.؟!]+")

# §3(b) MSA stock-transition clichés — substring-matched against every narration field.
BANNED_PHRASES = (
    "في الختام",
    "وفي نهاية المطاف",
    "تجدر الإشارة إلى أن",
    "من الجدير بالذكر",
    "لا يخفى على أحد",
    "وخلاصة القول",
    "في نهاية المطاف",
    "جدير بالذكر أن",
    "وفي الختام",
    "مما لا شك فيه",
)

# §3 bounded regenerate loop, mirroring ask_json's own bounded-retry philosophy.
SCRIPT_GEN_ATTEMPTS = 2

# §4 structural-variety choices, picked fresh per run (no seed — daily cron wants variety).
REVEAL_SHAPES = ("chronological", "reveal-first")

PROMPT_TMPL = """
Write a fluent Modern Standard Arabic (الفصحى) narration script for a YouTube
video. Name the familiar subject in the title. Explicitly label legends.
Use landscapes or objects only for sacred figures. Never depict prophets or
Companions. Never request embedded Arabic text or fake historical photographs.

Country: {country}
Topic: {topic}
Specific anchor: {anchor}

Structural instructions for this run (vary the arc — don't default to the same shape
every time):
- Subtopic #{twist_index} should carry the most surprising or reveal-like beat of the
  video — the fact most likely to make a viewer stop scrolling.
- Overall structure: {structure_instruction}

Return ONLY raw JSON in exactly this shape, no markdown fences:
{{
  "video_title": "short catchy Arabic YouTube title, <={title_max} characters",
  "description": "2-3 sentence Arabic YouTube description",
  "intro": "15-25 second spoken narration (roughly 45-70 Arabic words). Open with a
            brief, warm greeting to a returning viewer in the style of a popular
            YouTube channel intro, naming the channel '{channel_name}', then set up
            the {n} sub-topics without listing them mechanically",
  "subtopics": [
    {{"bubble_title": "2-3 word Arabic label for the on-screen bubble",
      "image_prompt_en": "concrete English archive search phrase containing the exact
                           subject, named place and event year when known, e.g.
                           'flood in Jeddah 2009, damaged street photograph'",
      "visual_evidence": {{"subject_en": "flood", "place_en": "Jeddah",
                           "event_year": 2009}},
      "narration": "30-45 second narration segment (roughly 90-130 Arabic
                    words), natural spoken register, vivid but factual"}},
    ... exactly {n} of these, one per sub-topic ...
  ],
  "outro": "10-15 second closing narration (roughly 30-45 Arabic words). Must end on
           one simple, concrete question directly about this video's story subject,
           explicitly inviting the viewer to answer in the comments"
}}

Replace the example visual_evidence values for every segment. subject_en must
be a specific event or object, not a generic skyline or sunset. place_en must
name a real place. event_year is an integer from 1000 through 2099 for a dated
event, or JSON null when the narrated subject is undated; never quote the year.
Write image_prompt_en with the exact words '<subject_en> in <place_en>' in that
order, followed by the year when known. The archive must be able to show that precise subject at that precise place and
event year. If no suitable archive image exists, choose a different concrete
subject from the narration; never substitute a generic city view or another
historical event. The search phrase must contain the exact subject, place and
year from visual_evidence. A missing place or unclear event must fail validation.

Use natural spoken MSA, no overly literary/written register.
Keep every bubble_title under 18 characters so it fits under the on-screen bubble.

Sentence rhythm (applies to intro, every subtopic narration, and outro):
- Prefer several short, syntactically self-contained sentences over one long compound
  sentence. This reads more naturally aloud and gives the text-to-speech engine cleaner
  places to breathe.
- Vary sentence length noticeably within each segment — mix short punchy sentences with
  occasional longer ones. Do not write a run of sentences that are all nearly the same
  length; that reads as robotic.
- Avoid stock MSA transition clichés (e.g. "في الختام", "تجدر الإشارة إلى أن", "من
  الجدير بالذكر", "لا يخفى على أحد"). Write plain, direct transitions instead.

Diacritization (tashkeel):
- Apply SELECTIVE tashkeel: add diacritics only on the specific words/letters where
  undiacritized MSA is genuinely ambiguous for a text-to-speech engine — gemination
  (shadda) and short-vowel quality on words a listener could otherwise mispronounce.
- Do NOT fully vocalize every letter of every word. Most of the text should remain
  normal undiacritized MSA; diacritics are a targeted disambiguation tool, not a
  transcription style.
"""

SUBTOPIC_KEYS = ("bubble_title", "image_prompt_en", "narration")
TOP_KEYS = ("video_title", "description", "intro", "subtopics", "outro")


def choose_structural_features() -> dict:
    """§4: pick a small combination of documentary-appropriate structural features.

    Factored out from main() so it's testable in isolation without a Claude call.
    """
    return {
        "twist_index": random.randint(1, N_SUBTOPICS),
        "structure": random.choice(REVEAL_SHAPES),
    }


def _sentence_word_counts(text: str) -> list[int]:
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(text) if s.strip()]
    return [len(s.split()) for s in sentences]


def _check_burstiness(text: str, label: str) -> None:
    counts = _sentence_word_counts(text)
    if len(counts) < 2:
        raise ValueError(
            f"{label} has fewer than 2 sentences ({len(counts)}) — natural narration "
            f"needs several short, self-contained sentences per §5 guidance, so this "
            f"segment fails the burstiness check by construction: {text!r}"
        )
    stddev = statistics.pstdev(counts)
    if stddev < BURSTINESS_MIN_STDDEV:
        raise ValueError(
            f"{label} sentence-length stddev is {stddev:.2f}, below "
            f"BURSTINESS_MIN_STDDEV={BURSTINESS_MIN_STDDEV} (word counts per sentence: "
            f"{counts}) — sentences are too uniform in length"
        )


def _check_banned_phrases(text: str, label: str) -> None:
    for phrase in BANNED_PHRASES:
        if phrase in text:
            raise ValueError(f"{label} contains banned stock phrase {phrase!r}: {text!r}")


def validate_script(script: object, *, require_visual_evidence: bool = False) -> dict:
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
    has_evidence = any("visual_evidence" in sub for sub in subs)
    if require_visual_evidence or has_evidence:
        for i, sub in enumerate(subs):
            try:
                visual_query.validate(sub["image_prompt_en"], sub.get("visual_evidence"))
            except ValueError as exc:
                raise ValueError(f"subtopic {i} visual evidence: {exc}") from exc

    # Over-long titles are rejected by the YouTube API, so catch it before the upload stage.
    if len(script["video_title"]) > TITLE_MAX_CHARS:
        raise ValueError(f"video_title is {len(script['video_title'])} chars, "
                         f"max {TITLE_MAX_CHARS}: {script['video_title']!r}")

    # §3(a)/(b) mechanical checks on every narration field: intro, each subtopic, outro.
    narration_fields = [("intro", script["intro"])]
    narration_fields += [(f"subtopic {i} narration", sub["narration"]) for i, sub in enumerate(subs)]
    narration_fields.append(("outro", script["outro"]))
    for label, text in narration_fields:
        _check_burstiness(text, label)
        _check_banned_phrases(text, label)

    return script


def main() -> None:
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))

    for attempt in range(1, SCRIPT_GEN_ATTEMPTS + 1):
        features = choose_structural_features()
        print(f"Structural features (attempt {attempt}/{SCRIPT_GEN_ATTEMPTS}): "
              f"twist_index={features['twist_index']}, structure={features['structure']}")
        structure_instruction = (
            "state the most surprising fact early (reveal-first), then unpack how it "
            "came to be across the remaining subtopics"
            if features["structure"] == "reveal-first"
            else "tell it in strict chronological order"
        )
        prompt = PROMPT_TMPL.format(
            country=idea["country"], topic=idea["topic"],
            anchor=idea.get("specific_anchor", ""), n=N_SUBTOPICS, title_max=TITLE_MAX_CHARS,
            twist_index=features["twist_index"],
            structure_instruction=structure_instruction,
            channel_name=CHANNEL_NAME,
        )
        try:
            script = validate_script(ask_json(prompt, record_writer=True),
                                     require_visual_evidence=True)
            break
        except ValueError:
            print(f"Script attempt {attempt}/{SCRIPT_GEN_ATTEMPTS} failed validation")
    else:
        raise ValueError(
            f"script generation failed validation after {SCRIPT_GEN_ATTEMPTS} attempts"
        ) from None

    (WORK / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    words = sum(len(s["narration"].split()) for s in script["subtopics"])
    print(f"Script generated: '{script['video_title']}' "
          f"({N_SUBTOPICS} subtopics, ~{words} narration words)")


def _self_check() -> None:
    """ponytail: the schema/mechanical checks and feature selection are the logic worth testing."""
    varied_narration = "هذا خبر قصير. لكن ما حدث بعده غيّر كل شيء بشكل جذري ومفاجئ للجميع. لماذا؟"
    good = {
        "video_title": "عنوان", "description": "وصف", "intro": varied_narration, "outro": varied_narration,
        "subtopics": [{"bubble_title": f"ب{i}", "image_prompt_en": "x", "narration": varied_narration}
                      for i in range(N_SUBTOPICS)],
    }
    assert validate_script(json.loads(json.dumps(good)))
    for mutate, why in [
        (lambda s: s.pop("intro"), "missing intro"),
        (lambda s: s["subtopics"].pop(), "7 subtopics"),
        (lambda s: s["subtopics"][3].update(narration="  "), "blank narration"),
        (lambda s: s.update(video_title="ط" * (TITLE_MAX_CHARS + 1)), "over-long title"),
        # §3(a): uniform sentence lengths (all 3 words) must fail burstiness.
        (lambda s: s.update(intro="كلمة كلمة كلمة. كلمة كلمة كلمة. كلمة كلمة كلمة."), "uniform sentence lengths"),
        # §3(a): fewer than 2 sentences is a burstiness failure by construction.
        (lambda s: s.update(outro="جملة واحدة فقط بدون أي فاصل آخر"), "single sentence, no burstiness signal"),
        # §3(b): banned stock phrase must be rejected.
        (lambda s: s["subtopics"][0].update(narration=f"{varied_narration} في الختام هذا مهم."), "banned phrase"),
    ]:
        bad = json.loads(json.dumps(good))
        mutate(bad)
        try:
            validate_script(bad)
            raise AssertionError(f"expected ValueError for {why}")
        except ValueError:
            pass

    # §3(a) sanity: a genuinely varied segment passes burstiness; a uniform one fails.
    _check_burstiness(varied_narration, "varied")  # must not raise
    try:
        _check_burstiness("كلمة كلمة. كلمة كلمة. كلمة كلمة.", "uniform")
        raise AssertionError("expected uniform sentence lengths to fail burstiness")
    except ValueError:
        pass

    # §4: structural feature selection always produces a valid combination.
    for _ in range(20):
        features = choose_structural_features()
        assert 1 <= features["twist_index"] <= N_SUBTOPICS
        assert features["structure"] in REVEAL_SHAPES

    print("generate_script self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
