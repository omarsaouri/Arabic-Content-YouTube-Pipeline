"""Stage 2 — write the MSA narration script via the subscription CLI."""
import json
import pathlib
import re
import statistics
import sys

from prepared_inputs import write_atomic
import formats
from models import ask_json
import visual_query

from config import WORK
TITLE_MAX_CHARS = 70
# The current voice speaks about 1.58 words per second (measured 2026-12-26), so this is
# roughly 7:15 to 8:50. The owner's target is 7 to 9 minutes.
MIN_WORDS, MAX_WORDS = 690, 835
MIN_SEGMENT_WORDS = 66  # the visual plan needs 40 seconds per segment


def shortest_part(fmt: formats.Format) -> int:
    """Each picture change needs about 5 seconds, so longer formats need longer parts."""
    return max(MIN_SEGMENT_WORDS, fmt.moments * 8)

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
SCRIPT_GEN_ATTEMPTS = 3

PROMPT_TMPL = """
Write a fluent Modern Standard Arabic (الفصحى) narration script for a YouTube
video. Name the familiar subject in the title. Explicitly label legends.
Use landscapes or objects only for sacred figures. Never depict prophets or
Companions. Never request embedded Arabic text or fake historical photographs.

Country: {country}
Topic: {topic}
Specific anchor: {anchor}

Format of this video. Follow it closely, because every video on the channel uses a
different one:
{structure}

Return ONLY raw JSON in exactly this shape, no markdown fences:
{{
  "video_title": "short catchy Arabic YouTube title, <={title_max} characters. It {title_style}",
  "description": "2-3 sentence Arabic YouTube description",
  "intro": "30-40 Arabic words. The first sentence drops the viewer into the single
            most surprising true moment of the story. No greeting, no channel name.
            By the third sentence promise one concrete thing the viewer will learn
            by the end, which the script must deliver",
  "subtopics": [
    {{"bubble_title": "{label}, in Arabic",
      "image_prompt_en": "flood in Jeddah 2009",
      "visual_evidence": {{"subject_en": "flood", "place_en": "Jeddah",
                           "event_year": 2009}},
      "narration": "{low}-{high} Arabic words, natural spoken register, vivid but
                    factual. Lead into the next one in varied ways: an unresolved
                    fact, a reversal, a cut to another place. At most two of
                    the {n} segments may end with a question"}},
    ... exactly {n} of these, one per part ...
  ],
  "outro": "20-30 Arabic words of closing narration that pays off the intro's promise. {ending}"
}}{verdict_rule}

Replace the example values for every subtopic. Use exactly three visual_evidence
keys: subject_en, place_en and event_year.
- subject_en names a specific event or object in one to three words. Each word
  starts with an English letter and uses only English letters, apostrophes or
  hyphens. Do not use any of these generic words: {generic_subjects}.
- place_en names a real location in one to three words. Each word starts with
  an uppercase English letter. The remaining characters may be English or
  accented Latin letters, apostrophes or hyphens. Do not use any of these
  generic words: {generic_places}.
- Use single spaces between words in both fields.
- Write image_prompt_en as the exact phrase '<subject_en> in <place_en>' plus
  a space and the event year if specified. Keep it 8 to 180 characters.
  Add no words after the place or year, and include no other 3- or 4-digit numbers.
- For a dated event from 1000 through 2099, use its unquoted integer year in
  event_year and repeat it exactly in image_prompt_en. For an undated subject,
  use JSON null and omit the year from the query. If the event predates 1000,
  choose an accurately described undated object or location detail from the
  narration and keep the historical date in the narration.
The archive must be able to show that precise subject at that precise place and
event year. If no suitable archive image exists, choose a different concrete
subject from the narration. Never substitute a generic city view or another
historical event.

Total length across intro, every narration and outro: {min_words} to {max_words} words.

Use natural spoken MSA, no overly literary/written register.
Keep every bubble_title under {label_max} characters so it fits on screen.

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
    if script.get("format", "object") not in formats.FORMATS:
        raise ValueError("unknown video format")
    fmt = formats.of(script)
    if not isinstance(subs, list) or len(subs) != fmt.parts:
        raise ValueError(f"expected exactly {fmt.parts} subtopics, got "
                         f"{len(subs) if isinstance(subs, list) else type(subs).__name__}")
    for i, sub in enumerate(subs):
        for key in SUBTOPIC_KEYS:
            if not isinstance(sub, dict) or not str(sub.get(key, "")).strip():
                raise ValueError(f"subtopic {i} is missing a non-empty '{key}'")
    if fmt.verdicts:
        verdicts = [sub.get("verdict") for sub in subs]
        if set(verdicts) - set(formats.VERDICTS) or len(set(verdicts)) < 2:
            raise ValueError(f"each subtopic needs a verdict from {list(formats.VERDICTS)}, not all the same")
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


def check_length(script: dict) -> None:
    parts = [script["intro"], *(sub["narration"] for sub in script["subtopics"]), script["outro"]]
    words = sum(len(part.split()) for part in parts)
    if not MIN_WORDS <= words <= MAX_WORDS:
        raise ValueError(f"narration totals {words} words; it must be {MIN_WORDS} to {MAX_WORDS}")


def main() -> None:
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))

    name = idea.get("format", "object")
    fmt = formats.FORMATS[name]
    print(f"Format: {name}")
    previous_error = None
    for attempt in range(1, SCRIPT_GEN_ATTEMPTS + 1):
        prompt = PROMPT_TMPL.format(
            country=idea["country"], topic=idea["topic"],
            anchor=idea.get("specific_anchor", ""), n=fmt.parts, title_max=TITLE_MAX_CHARS,
            structure=fmt.structure, title_style=fmt.title, ending=fmt.ending,
            low=fmt.words[0], high=fmt.words[1], label=fmt.label or "2-3 word name of this part",
            label_max=18 if fmt.grid else 26,
            verdict_rule=("\nEach part also has \"verdict\": exactly one of "
                          + ", ".join(formats.VERDICTS) + "." if fmt.verdicts else ""),
            min_words=MIN_WORDS, max_words=MAX_WORDS,
            generic_subjects=", ".join(sorted(visual_query.GENERIC_SUBJECT)),
            generic_places=", ".join(sorted(visual_query.GENERIC_PLACE)),
        )
        if previous_error is not None:
            prompt += (
                "\nThe previous script was rejected for the following validation error. "
                "Correct that issue and return a complete script that follows all the rules.\n"
                f"Validation error: {previous_error}\n"
            )
        candidate = ask_json(prompt, record_writer=True)
        if isinstance(candidate, dict):
            candidate["format"] = name
        try:
            script = validate_script(candidate, require_visual_evidence=True)
            short = [i for i, sub in enumerate(script["subtopics"])
                     if len(sub["narration"].split()) < shortest_part(fmt)]
            if short:
                raise ValueError(f"subtopics {short} have fewer than {shortest_part(fmt)} words")
            try:
                check_length(script)
            except ValueError as exc:
                # A slightly long video beats no video: the export check still caps it at 10:00.
                if attempt < SCRIPT_GEN_ATTEMPTS:
                    raise
                print(f"Accepting off-target length: {exc}", file=sys.stderr)
            break
        except ValueError as exc:
            previous_error = str(exc)
            print(f"Script attempt {attempt}/{SCRIPT_GEN_ATTEMPTS} failed validation: "
                  f"{previous_error}", file=sys.stderr, flush=True)
    else:
        raise ValueError(
            f"script generation failed validation after {SCRIPT_GEN_ATTEMPTS} attempts"
        ) from None

    write_atomic(WORK / "script.json", script)
    words = sum(len(s["narration"].split()) for s in script["subtopics"])
    print(f"Script generated: '{script['video_title']}' "
          f"({fmt.parts} parts, ~{words} narration words)")


def _self_check() -> None:
    """ponytail: the schema/mechanical checks and feature selection are the logic worth testing."""
    varied_narration = "هذا خبر قصير. لكن ما حدث بعده غيّر كل شيء بشكل جذري ومفاجئ للجميع. لماذا؟"
    good = {
        "video_title": "عنوان", "description": "وصف", "intro": varied_narration, "outro": varied_narration,
        "subtopics": [{"bubble_title": f"ب{i}", "image_prompt_en": "x", "narration": varied_narration}
                      for i in range(8)],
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

    for size, fits in ((60, False), (80, True), (120, False)):
        sized = {"intro": "ك " * 35, "outro": "ك " * 25,
                 "subtopics": [{"narration": "ك " * size}] * 8}
        try:
            check_length(sized)
            assert fits, size
        except ValueError:
            assert not fits, size

    # Every format must be able to satisfy the length rules it is given.
    for name, fmt in formats.FORMATS.items():
        assert shortest_part(fmt) <= fmt.words[0], name
        assert MIN_WORDS <= fmt.parts * fmt.words[0] + 60 and fmt.parts * fmt.words[1] + 65 <= MAX_WORDS, name
        assert formats.sequence(fmt.images, fmt.moments)
    myth = json.loads(json.dumps(good)) | {"format": "myth", "subtopics": good["subtopics"][:4]}
    for verdicts, fits in ((["حقيقة", "خرافة", "خرافة", "حقيقة"], True), (["خرافة"] * 4, False),
                           ([None] * 4, False)):
        myth["subtopics"] = [dict(sub, verdict=v) for sub, v in zip(good["subtopics"], verdicts)]
        try:
            validate_script(myth)
            assert fits, verdicts
        except ValueError:
            assert not fits, verdicts

    print("generate_script self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
