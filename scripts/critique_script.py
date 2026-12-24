"""Stage 2b — gate the generated script with a three-critic, two-round debate.

Mirrors generate_idea.py's pick_best/IdeaQualityError hard-floor pattern: this stage
NEVER regenerates the script on failure, it only judges and gates (see
docs/improvement-plan.md §2). Regenerate-on-failure, bounded outer attempts, is a
plausible future enhancement — not built here, same as the idea stage doesn't
auto-regenerate past a failed floor either.
"""
import hashlib
import json
import pathlib
import statistics
import sys

from models import ModelError, ask_json

from prepared_inputs import write_atomic
from config import WORK

AXES = ("fluency", "coherence", "instruction_following", "register_adherence", "consistency")
SCRIPT_QUALITY_FLOOR = 3  # out of 5, per axis — start conservative, tune empirically


class ScriptQualityError(RuntimeError):
    """No axis cleared the quality floor after debate — a rubric problem, not a crash."""


# --- Role prompts -----------------------------------------------------------
# Each role scores all five axes every round, but is framed to scrutinize one pair
# hardest (docs/improvement-plan.md §2, "three role-differentiated critics"). None of
# these roles verify facts against the real world — only against the script's own
# specific_anchor and its other segments (the plan's honesty caveat).

RESPONSE_SHAPE = """
Respond with ONLY raw JSON, no markdown fences, in exactly this shape:
{{"scores": {{"fluency": 1-5, "coherence": 1-5, "instruction_following": 1-5,
              "register_adherence": 1-5, "consistency": 1-5}},
  "reasons": {{"fluency": "...", "coherence": "...", "instruction_following": "...",
               "register_adherence": "...", "consistency": "..."}}}}
"""

ROLE_PROMPTS = {
    "fact_auditor": """
You are a skeptical fact-checking editor reviewing an Arabic (MSA) YouTube narration
script before it airs. Treat every named date, person, or place in the script as
UNVERIFIED until the script's own "specific_anchor" below gives a checkable reason to
accept it — you are checking the script against ITSELF and its stated anchor, not
against outside/real-world knowledge you might have. Actively hunt for any claim in one
subtopic that contradicts a claim in another subtopic (a date, name, or place stated
differently twice).

Specific anchor: {anchor}

Script:
{script}

Score all five axes below (1-5 each), but scrutinize instruction_following (does each
segment actually deliver on the specific_anchor rather than generic filler?) and
consistency (cross-subtopic contradictions) hardest.
""",
    "register_judge": """
You are a native-MSA broadcast editor reviewing an Arabic (الفصحى) YouTube narration
script as if preparing it for voice-over recording. Flag anything that reads translated,
stilted, or overly literary/Classical rather than natural spoken MSA, and anything that
drifts toward a dialect instead of MSA.

Script:
{script}

Score all five axes below (1-5 each), but scrutinize fluency (smooth natural grammar and
sentence structure) and register_adherence (does it stay in natural spoken MSA rather
than drifting literary/Classical or into dialect?) hardest.
""",
    "pacing_editor": """
You are a documentary editor reviewing the 8-segment arc of an Arabic (MSA) YouTube
narration script for pacing. Judge whether the sequence of subtopics flows and holds
attention as a WHOLE arc — not just whether each segment reads fine in isolation.

Script:
{script}

Score all five axes below (1-5 each), but scrutinize coherence (logical flow and
connection across the full 8-segment sequence) hardest.
""",
}

ROLE_LABELS = {
    "fact_auditor": "Fact-and-anchor auditor",
    "register_judge": "Register/fluency judge",
    "pacing_editor": "Pacing/coherence editor",
}

ROUND2_SUFFIX = """

Here are your peers' round-1 scores and reasons. Reconsider your own scores in light of
theirs, then confirm or revise. Return your own updated verdict in the same JSON shape —
not theirs.

{peer_verdicts}
"""


def _script_for_prompt(script: dict) -> str:
    return json.dumps(script, ensure_ascii=False, indent=2)


def _peer_verdicts_block(role: str, round1: dict[str, dict]) -> str:
    parts = []
    for other_role, verdict in round1.items():
        if other_role == role:
            continue
        parts.append(f"{ROLE_LABELS[other_role]}:\n" + json.dumps(verdict, ensure_ascii=False, indent=2))
    return "\n\n".join(parts)


def validate_verdict(verdict: object) -> dict:
    """Fail loudly on a malformed critic reply rather than aggregating junk."""
    if not isinstance(verdict, dict):
        raise ValueError(f"expected a JSON object, got {type(verdict).__name__}")
    scores = verdict.get("scores")
    if not isinstance(scores, dict):
        raise ValueError("verdict missing scores object")
    missing = set(AXES) - set(scores)
    if missing:
        raise ValueError(f"verdict scores missing axes: {sorted(missing)}")
    for axis in AXES:
        val = scores[axis]
        if type(val) not in (int, float) or not (1 <= val <= 5):
            raise ValueError(f"axis {axis!r} score out of range 1-5")
    return dict(verdict, scores={axis: scores[axis] for axis in AXES})


def judge(prompt: str) -> dict:
    writer = (WORK / "writer.txt").read_text(encoding="utf-8")
    if writer not in ("claude", "codex", "openai-api"):
        raise ValueError("Unknown writer")
    return ask_json(prompt, exclude=writer)


def run_role(role: str, script: dict, anchor: str) -> dict:
    prompt = ROLE_PROMPTS[role].format(anchor=anchor, script=_script_for_prompt(script)) + RESPONSE_SHAPE
    return validate_verdict(judge(prompt))


def run_role_round2(role: str, script: dict, anchor: str, round1: dict[str, dict]) -> dict:
    prompt = (ROLE_PROMPTS[role].format(anchor=anchor, script=_script_for_prompt(script))
              + RESPONSE_SHAPE
              + ROUND2_SUFFIX.format(peer_verdicts=_peer_verdicts_block(role, round1)))
    return validate_verdict(judge(prompt))


def aggregate_medians(verdicts: dict[str, dict]) -> dict[str, float]:
    """Median per axis across the three (round-2) verdicts — robust to one outlier."""
    return {axis: statistics.median(v["scores"][axis] for v in verdicts.values()) for axis in AXES}


def check_floor(medians: dict[str, float], per_critic_scores: dict[str, dict]) -> list[str]:
    """Return failing axes (empty = pass).

    Fails an axis if its median is below SCRIPT_QUALITY_FLOOR, OR if >=2 of 3 critics
    independently scored it below the floor — sharp majority disagreement on a
    below-floor call is treated as a fail signal even when the median looks borderline
    (docs/improvement-plan.md §2, "Aggregation").
    """
    failing = []
    for axis in AXES:
        below_count = sum(1 for v in per_critic_scores.values() if v["scores"][axis] < SCRIPT_QUALITY_FLOOR)
        if medians[axis] < SCRIPT_QUALITY_FLOOR or below_count >= 2:
            failing.append(axis)
    return failing


def main() -> None:
    script_bytes = (WORK / "script.json").read_bytes()
    idea_bytes = (WORK / "idea.json").read_bytes()
    script = json.loads(script_bytes)
    idea = json.loads(idea_bytes)
    anchor = idea.get("specific_anchor", "")

    # Round 1 — three independent calls, one per role, each blind to the others.
    # These three calls are independent and could be parallelized later; kept
    # sequential here for simplicity, matching the rest of the pipeline's style.
    round1 = {role: run_role(role, script, anchor) for role in ROLE_PROMPTS}
    print(f"Round 1 verdicts: { {r: v['scores'] for r, v in round1.items()} }")

    # Round 2 — each role reconsiders, shown its peers' round-1 verdicts.
    round2 = {role: run_role_round2(role, script, anchor, round1) for role in ROLE_PROMPTS}
    print(f"Round 2 verdicts: { {r: v['scores'] for r, v in round2.items()} }")

    medians = aggregate_medians(round2)
    failing = check_floor(medians, round2)

    critique = {
        "script_sha256": hashlib.sha256(script_bytes).hexdigest(),
        "idea_sha256": hashlib.sha256(idea_bytes).hexdigest(),
        "round1": round1,
        "round2": round2,
        "medians": medians,
        "floor": SCRIPT_QUALITY_FLOOR,
        "failing_axes": failing,
        "passed": not failing,
    }
    if ((WORK / "script.json").read_bytes() != script_bytes
            or (WORK / "idea.json").read_bytes() != idea_bytes):
        raise ScriptQualityError("Script or idea changed during critique")
    write_atomic(WORK / "script_critique.json", critique)

    if failing:
        raise ScriptQualityError(
            f"Script failed quality floor (>={SCRIPT_QUALITY_FLOOR}/5) on axes: {failing}. "
            f"Medians: {json.dumps(medians, ensure_ascii=False)}"
        )
    print(f"Script critique passed: medians={json.dumps(medians, ensure_ascii=False)}")


def _self_check() -> None:
    """ponytail: pure aggregation/floor logic only — no Claude CLI calls, no network."""
    def verdict(**scores: int) -> dict:
        full = {axis: 5 for axis in AXES}
        full.update(scores)
        return {"scores": full, "reasons": {axis: "x" for axis in AXES}}

    # (1) three all-5 verdicts pass
    v_all5 = {"fact_auditor": verdict(), "register_judge": verdict(), "pacing_editor": verdict()}
    medians = aggregate_medians(v_all5)
    assert all(m == 5 for m in medians.values())
    assert check_floor(medians, v_all5) == []

    # (2) three all-2 verdicts fail on every axis
    v_all2 = {r: verdict(**{a: 2 for a in AXES}) for r in ("fact_auditor", "register_judge", "pacing_editor")}
    medians = aggregate_medians(v_all2)
    failing = check_floor(medians, v_all2)
    assert set(failing) == set(AXES), failing

    # (3) median robust to a single outlier: two critics at 4, one at 1 on fluency ->
    # median 4 (passes on median), and only 1 of 3 is below floor -> majority rule doesn't
    # trip either -> axis passes overall.
    v_outlier = {
        "fact_auditor": verdict(fluency=4),
        "register_judge": verdict(fluency=4),
        "pacing_editor": verdict(fluency=1),
    }
    medians = aggregate_medians(v_outlier)
    assert medians["fluency"] == 4
    assert "fluency" not in check_floor(medians, v_outlier)

    # (4) two-of-three below floor on an axis fails via majority rule, exercised with
    # scores 2, 2, 5 -> median is 2 (already below floor here, but the point of this
    # case is the majority-rule path: 2 of 3 critics are below SCRIPT_QUALITY_FLOOR).
    v_majority = {
        "fact_auditor": verdict(consistency=2),
        "register_judge": verdict(consistency=2),
        "pacing_editor": verdict(consistency=5),
    }
    medians = aggregate_medians(v_majority)
    assert medians["consistency"] == 2
    assert "consistency" in check_floor(medians, v_majority)

    # validate_verdict rejects malformed replies rather than aggregating junk
    try:
        validate_verdict({"scores": {a: 5 for a in AXES if a != "consistency"}})
        raise AssertionError("expected ValueError for missing axis")
    except ValueError:
        pass
    try:
        validate_verdict({"scores": {**{a: 5 for a in AXES}, "fluency": 9}})
        raise AssertionError("expected ValueError for out-of-range score")
    except ValueError:
        pass

    print("critique_script self-check ok")


def cli() -> None:
    if "--self-check" in sys.argv:
        _self_check()
    else:
        try:
            main()
        except ModelError as exc:
            if str(exc) != "account_total_unverified":
                raise
            raise SystemExit("FAIL: account_total_unverified: record this month's OpenAI total") from None


if __name__ == "__main__":
    cli()
