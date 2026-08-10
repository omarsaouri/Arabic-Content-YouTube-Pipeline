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
