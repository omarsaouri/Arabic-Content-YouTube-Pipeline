"""Stage 1 — pick a niche topic via the Claude Code CLI (generate -> critic -> hard floor)."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

STATE_FILE = pathlib.Path("state/topics_used.json")
WORK = pathlib.Path("work")

CLI_TIMEOUT = 600          # seconds; web-search-grounded calls are slow
CLI_ATTEMPTS = 3           # bounded — never a while-true retry loop
CLI_BACKOFF = 5            # seconds, multiplied by attempt number

NOVELTY_FLOOR = 6
WATCHABILITY_FLOOR = 6

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


class IdeaQualityError(RuntimeError):
    """No candidate cleared the novelty/watchability floor — a rubric problem, not a crash."""


def _strip_fences(text: str) -> str:
    """Models sometimes wrap JSON in markdown fences despite instructions."""
    return _FENCE_RE.sub("", text.strip())


def ask_claude_json(prompt: str, allowed_tools: str | None = None) -> dict:
    """Invoke Claude Code CLI headlessly and parse a JSON reply.

    Single choke point for talking to Claude — retry/parse logic lives only here.
    The prompt goes in on stdin, not argv: on Windows `claude` is a .cmd shim and
    cmd.exe would re-parse quotes/specials in a long prompt argument.
    Runs from the system temp dir so this repo's CLAUDE.md is not auto-discovered
    and injected into the content prompts.
    """
    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError("`claude` not found on PATH — check the PATH exported in run_pipeline.sh")
    cmd = [claude_bin, "-p", "--output-format", "json"]
    if allowed_tools:
        cmd += ["--allowedTools", allowed_tools]

    last_error: Exception | None = None
    for attempt in range(1, CLI_ATTEMPTS + 1):
        result = None
        try:
            result = subprocess.run(
                cmd, input=prompt,
                capture_output=True, text=True, encoding="utf-8",
                timeout=CLI_TIMEOUT, check=True,
                env=os.environ,          # inherit HOME/CLAUDE_CONFIG_DIR from run_pipeline.sh
                cwd=tempfile.gettempdir(),
            )
            # `claude --output-format json` wraps the run in metadata; the model's
            # final text reply is under the "result" key of the top-level object.
            envelope = json.loads(result.stdout)
            if envelope.get("is_error"):
                raise RuntimeError(f"claude reported an error: {envelope.get('result')!r}")
            return json.loads(_strip_fences(envelope["result"]))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                json.JSONDecodeError, KeyError, RuntimeError) as exc:
            last_error = exc
            # exc.stderr only exists for subprocess errors; for a JSON parse failure the
            # process exited 0, so the useful detail is on `result` (stdout/stderr) instead.
            stderr = getattr(exc, "stderr", None) or (result.stderr if result else "") or ""
            stdout_snippet = result.stdout[:300] if result else ""
            print(f"  claude call failed (attempt {attempt}/{CLI_ATTEMPTS}): "
                  f"{type(exc).__name__}: {exc} stderr={stderr[:300]!r} stdout={stdout_snippet!r}",
                  file=sys.stderr)
            if attempt < CLI_ATTEMPTS:
                time.sleep(CLI_BACKOFF * attempt)

    raise RuntimeError(f"claude CLI failed after {CLI_ATTEMPTS} attempts") from last_error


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

Currently trending in the Arab world (for INSPIRATION ONLY — these are NOT
candidates themselves, they fail the novelty test by definition since they are
already widely known right now; use them only to find a specific, niche angle
connected to WHY something is currently visible, not to propose the trending
subject itself). Ignore any music releases, gaming content, sports results, or
general entertainment/celebrity items in this list — they are not relevant to
this channel's scope no matter how prominent they are:
{trending}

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

Write every field in ENGLISH — the Arabic narration is written in a later
step, and these fields are also used as English image-search queries.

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
- topical_relevance: does this candidate connect to something currently
  visible/trending in the Arab world (see trending list below), via a niche
  angle rather than the trending subject itself? 0 = no connection, 10 =
  strong, well-chosen connection. This score is ADVISORY ONLY — it never
  overrides novelty/watchability, it only breaks ties among candidates that
  already clear the floor on those two axes. Music releases, gaming content,
  sports results, and general entertainment/celebrity items in the trending
  list are noise, not signal — never award topical_relevance for a connection
  to one of those.

Currently trending (for topical_relevance scoring context only):
{trending}

REJECT (score novelty <= 3) anything resembling: {negatives}

Candidates:
{candidates}

Respond with ONLY raw JSON, no markdown fences:
{{"scored": [
  {{"index": 0, "novelty": 0-10, "watchability": 0-10, "topical_relevance": 0-10, "reason": "..."}},
  ...
], "best_index": <int, the single best candidate index>}}
"""

CANDIDATE_KEYS = {"country", "topic", "category", "specific_anchor"}


def validate_candidates(candidates: object) -> list[dict]:
    """Fail loudly on a malformed reply rather than passing junk downstream."""
    if not isinstance(candidates, list) or len(candidates) < 2:
        raise ValueError(f"expected a list of >=2 candidates, got {candidates!r}")
    for i, cand in enumerate(candidates):
        missing = CANDIDATE_KEYS - set(cand or {})
        if missing:
            raise ValueError(f"candidate {i} missing keys: {sorted(missing)}")
    return candidates


def pick_best(candidates: list[dict], verdict: dict) -> int:
    """Hard floor enforced in Python — the model's best_index does not get the final word."""
    scored = {int(s["index"]): s for s in verdict["scored"] if int(s["index"]) < len(candidates)}
    viable = [
        i for i, s in scored.items()
        if s["novelty"] >= NOVELTY_FLOOR and s["watchability"] >= WATCHABILITY_FLOOR
    ]
    if not viable:
        raise IdeaQualityError(
            "No candidate cleared the novelty/watchability bar "
            f"(>={NOVELTY_FLOOR}/{WATCHABILITY_FLOOR}) — rerun rather than fall back "
            f"to a weak topic. Scores: {json.dumps(list(scored.values()), ensure_ascii=False)}"
        )
    best = verdict.get("best_index")
    if best in viable:
        return best
    # Tiebreak among floor-clearing candidates: topical_relevance first (advisory
    # only — it never rescues a candidate below the floor, see the `viable` filter
    # above), falling back to the original novelty+watchability tiebreak when no
    # candidate carries a topical_relevance score (older verdicts / empty trending).
    if any("topical_relevance" in scored[i] for i in viable):
        return max(viable, key=lambda i: scored[i].get("topical_relevance", 0))
    return max(viable, key=lambda i: scored[i]["novelty"] + scored[i]["watchability"])


def main() -> None:
    WORK.mkdir(exist_ok=True)
    history = (json.loads(STATE_FILE.read_text(encoding="utf-8"))
               if STATE_FILE.exists() else {"topics": []})
    used = history["topics"]
    negatives = "; ".join(NEGATIVE_EXAMPLES)

    # Trending is advisory-only inspiration (docs/improvement-plan.md §1) — this read
    # is deliberately lenient (unlike STATE_FILE above): a missing/malformed
    # trending.json just means fetch_trending.py didn't run or degraded to empty,
    # never a reason to fail idea generation.
    trending_path = WORK / "trending.json"
    try:
        trending = json.loads(trending_path.read_text(encoding="utf-8")) if trending_path.exists() else []
        if not isinstance(trending, list):
            trending = []
    except (json.JSONDecodeError, OSError) as exc:
        print(f"  trending.json unreadable, proceeding without it: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        trending = []
    trending_titles = [t.get("title", "") for t in trending if isinstance(t, dict) and t.get("title")]
    trending_str = "; ".join(trending_titles) if trending_titles else "(none available)"

    # Pass 1 — propose 5 candidates, grounded in web search, against an
    # explicit anti-cliché rubric and negative examples.
    candidates = validate_candidates(ask_claude_json(
        CANDIDATE_PROMPT_TMPL.format(used=json.dumps(used, ensure_ascii=False),
                                      negatives=negatives, trending=trending_str),
        allowed_tools="WebSearch,WebFetch",
    )["candidates"])
    print(f"Candidates proposed: {len(candidates)}")

    # Pass 2 — a separate, adversarial pass whose only job is to score and
    # reject. Splitting "generate" from "judge" into different calls avoids
    # the model being lenient on its own output in a single pass.
    verdict = ask_claude_json(CRITIC_PROMPT_TMPL.format(
        negatives=negatives, trending=trending_str,
        candidates=json.dumps(candidates, ensure_ascii=False, indent=2),
    ))

    chosen_idx = pick_best(candidates, verdict)
    scored = {int(s["index"]): s for s in verdict["scored"]}
    idea = dict(candidates[chosen_idx])
    idea["novelty_score"] = scored[chosen_idx]["novelty"]
    idea["watchability_score"] = scored[chosen_idx]["watchability"]
    idea["topical_relevance_score"] = scored[chosen_idx].get("topical_relevance", 0)

    (WORK / "idea.json").write_text(json.dumps(idea, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Idea selected: {idea['topic']} ({idea['country']}) "
          f"[novelty={idea['novelty_score']}, watchability={idea['watchability_score']}, "
          f"topical_relevance={idea['topical_relevance_score']}]")


def _self_check() -> None:
    """ponytail: smallest check that the hard floor and JSON parsing actually hold."""
    assert _strip_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    cands = [{"country": "c", "topic": "t", "category": "g", "specific_anchor": "a"} for _ in range(3)]
    assert validate_candidates(cands) is cands
    # best_index points at a candidate below the floor -> overridden, not trusted
    verdict = {"scored": [{"index": 0, "novelty": 2, "watchability": 9},
                          {"index": 1, "novelty": 8, "watchability": 7},
                          {"index": 2, "novelty": 9, "watchability": 8}],
               "best_index": 0}
    assert pick_best(cands, verdict) == 2
    verdict["best_index"] = 1
    assert pick_best(cands, verdict) == 1
    # nothing clears the floor -> loud, distinct failure
    try:
        pick_best(cands, {"scored": [{"index": 0, "novelty": 3, "watchability": 9}], "best_index": 0})
        raise AssertionError("expected IdeaQualityError")
    except IdeaQualityError:
        pass
    try:
        validate_candidates([{"country": "c"}, {"country": "d"}])
        raise AssertionError("expected ValueError")
    except ValueError:
        pass

    # topical_relevance breaks ties among floor-clearing candidates when best_index
    # itself isn't viable (forces pick_best into the tiebreak branch)...
    trend_verdict = {"scored": [{"index": 0, "novelty": 7, "watchability": 7, "topical_relevance": 1},
                                {"index": 1, "novelty": 7, "watchability": 7, "topical_relevance": 9},
                                {"index": 2, "novelty": 2, "watchability": 9, "topical_relevance": 10}],
                      "best_index": 2}
    # index 2 fails the novelty floor despite the highest topical_relevance -> must not win
    assert pick_best(cands, trend_verdict) == 1
    # ...and a high topical_relevance can never rescue a sub-floor candidate even when
    # it's the ONLY scored candidate (no other viable option to fall back to either)
    try:
        pick_best(cands, {"scored": [{"index": 0, "novelty": 2, "watchability": 9,
                                       "topical_relevance": 10}], "best_index": 0})
        raise AssertionError("expected IdeaQualityError")
    except IdeaQualityError:
        pass
    # missing topical_relevance on all candidates -> falls back to novelty+watchability
    no_trend_verdict = {"scored": [{"index": 0, "novelty": 8, "watchability": 6},
                                   {"index": 1, "novelty": 6, "watchability": 6}],
                         "best_index": 5}  # out of range -> forces tiebreak branch
    assert pick_best(cands, no_trend_verdict) == 0
    print("generate_idea self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
