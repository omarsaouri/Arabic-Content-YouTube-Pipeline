# Historical project build guide

This is the former repository agent guide, retained for detailed stage and
review guidance. Follow the active AGENTS.md, OMA-2 mission and current task
for operational rules; they supersede any conflicting model, account,
schedule, budget or launch language below.

## Project toolchain and repair (22 December 2026)

Run from this checkout, with no system Python, Homebrew path, or old `.venv`:

```sh
./scripts/setup.sh # verifies shared prefix; bootstraps locally if missing
export TOOLCHAIN="/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin"
./scripts/doctor.sh --offline
TOOLCHAIN="${TOOLCHAIN%/bin}"
export PATH="$TOOLCHAIN/bin:$PATH"
PYTHONPATH="$PWD/scripts" "$TOOLCHAIN/bin/python" -m unittest discover -s tests -v
SKIP_UPLOAD=1 PRIVACY_STATUS=private ./run_pipeline.sh --prepare-only
```

`setup.sh` downloads pinned micromamba 2.5.0 into the ignored local
`.toolchain-bootstrap`, creates `.toolchain` from conda-forge Python 3.12.16,
pip 25.3 and ffmpeg 7.1.1, then installs pinned `requirements.txt`. It is safe
to run twice. `doctor.sh` checks exact paths, versions, imports, Arabic font
shaping, and ffmpeg capabilities. Run it at session start, in every new
worktree, and before every production job. The launcher runs it automatically.
Use `doctor.sh` without `--offline` when package-network access needs checking.
No login, token, or live upload belongs in the runner. Full private runs are
owner or restored Mac-job work only. The synthetic 20-second smoke render is
`PATH="$PWD/.toolchain/bin:$PATH" .toolchain/bin/python scripts/render_smoke.py`.
It writes only ignored diagnostic files and does not upload.
For an owner-authorized explicit private test of a completed Studio export,
resume only the named job with `PRIVATE_TEST_AUTO_REVIEW=1`,
`PRIVATE_TEST_JOB=<exact job name>`, `PRIVACY_STATUS=private` and `SKIP_UPLOAD=0`.
This calls the full deterministic `export_checks.check_export` on the actual
video before any insert. Other uploads retain independent signed review.

Repair in this order, once per step and at most three approaches: read the
exact error, consult `docs/repair-playbook.md`, rerun setup and doctor, install
the missing tool in this project, try an equivalent tool in the runner, then
move only an impossible step to an owner or Mac-scheduler script. Continue
independent work. Do not disable sandboxing, copy credentials, use sudo, alter
outside-project files, weaken tests, spend or publish without authority, or add
new approval gates. After a fix, record symptom, exact error, cause, remedy and
check in the playbook; add a doctor check and carry reusable fixes into the
project template. Pass these setup and repair rules to any future hire.

## Current mission policy (22 December 2026)

The OMA-2 revision 2 mission and its nightly rules supersede older account,
budget, work-hour, model and reporting language in this file and `Plan.md`.
Agent work runs in Africa/Casablanca 19:00–00:00 and 00:01–05:00, with saved
handover at 23:45 and 04:45. Nightly video is first in Session 2. Only Chief
of Staff contacts the owner. Chief, Engineer, CTO and leads use the managed
OpenAI API for agent work; other agents use verified Claude/ChatGPT subscriptions.
At $150 actual OpenAI API usage per calendar month across all channel work,
leadership moves to subscriptions and API spending stops until reset. Include
setup, production and retry costs once; unknown cost blocks further API spend
until reconciled. Respect platform controls. Do not create accounts or services.
For production text, use verified subscriptions, move to the other at a limit,
then the API only through a supported authenticated, metered route while budget
remains. Return to subscriptions as soon as one resets. Image and voice should
try Antigravity/Gemini subscription only after its media operations are verified;
otherwise use the existing tested Wikimedia/Pollinations and edge-tts paths.
No public upload before the owner's exact “approved for launch”; do not change
historical uploads. A full private run and actual-result review must pass before
the 02:00 job is restored. Only the Engineer may merge tested work to master
with Chief authorization. No deployment during 01:30 through nightly completion.
OMA-19 permits the owner Mac's existing scoped `pmset disablesleep` facility
inside a locked production run only. Runner agents never invoke sudo or change
machine settings. The run reads the prior state, restores only its own change,
and never forces the Mac to sleep on exit. Hardware proof is separate from
offline fixtures; keep the lid open when that proof is unavailable.

Instructions for Claude Code when working in this repository. Read this fully before writing or running anything.

## What this project is

A daily-cron pipeline that generates a topic about an Arab country, writes an MSA narration script, synthesizes voiceover, builds a 4×2 bubble-grid video with zoom-to-subtopic animation and karaoke captions, and publishes it to YouTube — fully unattended once running. Full stage-by-stage design, all code samples, and the mermaid diagrams are in `Plan.md` in this repo. **That file is the source of truth for architecture and code shape — implement from it, don't redesign around it.** This file (`CLAUDE.md`) governs *how* you build it: order of operations, safety gates, and things you must never do.

If `Plan.md` is missing from the repo, stop and ask the user for it before writing pipeline code — don't reconstruct the design from memory or improvise a different architecture.

## Hard constraints — never violate these

1. **Follow the current mission policy above.** Use only verified account capabilities and a supported authenticated route. Never use an API key as an included subscription, bypass a platform limit, or spend against an unverified shared account total. Record actual charges once, including setup and retries. Stop API spending at the $150 monthly cutoff. A failed provider operation must remain visible.
2. **Never commit secrets.** `.env`, `secrets/youtube_token.json`, and anything else holding credentials must be in `.gitignore` from the very first commit, before any code that reads them exists. Verify `git status` doesn't show these files before every commit you make.
3. **Force private uploads until the owner replies exactly "approved for launch" after reviewing the private full day.** Then publish new approved releases publicly. Never change existing uploads without separate permission.
4. **Schedule changes are permitted only after a successful full test run.**
5. **Respect quotas — don't retry-loop against them.** YouTube's `videos.insert` costs 1,600/10,000 daily units; the Claude CLI and edge-tts calls should have bounded retries (2-3 attempts, short backoff), never unbounded while-true retry loops. A failed run should fail loudly and stop, not hammer an API.
6. **No silent fallbacks that hide failures.** If image fetch, TTS, or a Claude CLI call fails, the pipeline must fail the run (non-zero exit, logged, notification fired) — never substitute placeholder content and continue as if nothing happened. A published video with broken captions or a missing bubble image is worse than a skipped day.
7. **Idempotent, safe-to-rerun scripts.** Every script should be safe to run twice in a row without corrupting state — write to temp files and rename, don't append blindly to files that could double-write, and `work/` gets wiped at the start of each run (not accumulated across runs).

## Build order

Implement and **manually verify each stage in isolation** before wiring it into the next. Do not write all seven stages and then start debugging — that makes failures hard to localize, and several of these stages (TTS timing, zoompan coordinates, ASS caption sync) are exactly the kind of thing that's cheap to verify individually and expensive to debug once composited.

1. **Scaffolding**: repo layout, `.gitignore`, `requirements.txt`, `.env.example`, `state/topics_used.json` seeded as `{"topics": []}`.
2. **Idea generation** (`generate_idea.py`): keep the 5-candidate generate → adversarial critic → hard-floor filter. Test standalone 3–5 times and verify each story is widely recognized with a fresh angle.
3. **Script generation** (`generate_script.py`): verify the JSON shape is always valid (exactly 8 subtopics, all required fields present) — add a schema check that raises clearly rather than passing malformed data downstream.
4. **Voiceover + timing** (`synthesize_audio.py`): verify `timeline.json` segment durations sum correctly and word timestamps are monotonically increasing. Listen to at least one full concatenated voiceover before trusting the timing math.
5. **Images** (`fetch_images.py`): verify the Wikimedia-first/Pollinations-fallback logic actually triggers both paths in testing (force a query that will fail Wikimedia to confirm the fallback works, don't just assume it does).
6. **Grid + zoom clips** (`build_grid.py`, `build_zoom_clips.py`): render the grid PNG and open it visually. Render one zoom clip and watch it — confirm the zoom target is actually centered on the right bubble, not off by a row/column (this is the most likely place for an off-by-one).
7. **Captions** (`build_captions.py`): open `captions.ass` and spot-check a few `Dialogue` lines against `timeline.json`'s word timestamps by hand before trusting the karaoke sync.
8. **Final render + upload** (`render_final.py`, `upload_youtube.py`): with `privacyStatus` forced to `"private"`, run the full pipeline end to end and watch the resulting video in full before writing the orchestration wrapper.
9. **Orchestration** (`run_pipeline.sh`): wire the verified stages together with logging, `nice`/`ionice`, and failure notification. Run it manually multiple times before touching a scheduler.
10. **Scheduling**: change the schedule only after the full test run passes.

## Rollout gates (do not skip)

- **Stage gate**: don't proceed to the next numbered stage above until the current one has been manually inspected and looks correct — this is not optional busywork, it's how you catch a wrong zoompan coordinate before it's buried under five more layers of pipeline.
- **Private-by-default gate**: all test uploads must be private. Follow rule 3 for launch.
- **Cron gate**: verify the pipeline manually several times, including a successful full run, before changing the schedule.
- **Idea-quality gate**: the recognition ≥7, fresh angle ≥6 and watchability ≥7 floors (each out of 10) in `generate_idea.py` (from the plan doc) must remain a code-level check, not just a prompt instruction — don't "simplify" it down to a single prompt during implementation for convenience. If a run produces zero viable candidates, that should surface as a distinct, loud failure mode (see plan doc §4.1), not a fallback to a weak topic.

## Coding standards

- Python 3.11+, type hints on function signatures, no bare `except:` — catch specific exceptions and log what failed and where.
- Every subprocess call (`claude`, `ffmpeg`) uses `check=True` (or explicit return-code handling) so failures propagate instead of silently producing empty/partial output files.
- Pin dependency versions in `requirements.txt` (already listed in the plan doc) — don't loosen pins for convenience, since `edge-tts` in particular wraps an unofficial API surface that can change shape.
- Extend `ask_claude_json` into one shared model wrapper for multiple models. Route all model calls through it.
- Config (voice name, canvas size, words-per-caption-line, etc.) belongs in constants at the top of each script or a shared `config.py` — not hardcoded inline in multiple places.
- Log meaningfully: each stage should print/log what it produced (topic chosen, duration synthesized, video ID uploaded) so `logs/YYYY-MM-DD.log` is enough to diagnose a failed run without re-running it.

## What not to do

- Don't add MoviePy or any heavier video framework "for convenience" — the plan deliberately uses raw ffmpeg for resource efficiency on a machine that isn't dedicated to this.
- Use paid image generation only within rule 1 and its account order.
- Don't collapse the generate/critic two-pass idea pipeline back into a single prompt "since it's simpler" — that was a deliberate design choice to fix a real quality problem, not incidental complexity.
- Don't have the pipeline auto-correct or auto-retry past a failed quality gate by loosening the gate — a failing gate should stop the run, not get bypassed.
- Don't write to `state/topics_used.json` or push to git anywhere except the single designated update step at the end of a successful run.

## Definition of done

The pipeline is ready to hand back to the user when: all 7 stages have been individually verified per the build order above, a full end-to-end manual run produces a video the user is satisfied with (grid layout, zoom timing, caption sync, voice quality, recognition and fresh angle), the upload defaults to private, secrets are gitignored and never appear in any commit, and the schedule gate has been respected. Report what was verified and whether launch approval is still pending.

## OMA-18 private trial candidate

For an explicit Chief-authorized trial after this branch is tested and merged
to clean master, run one command on the Mac:

```sh
./scripts/private_fresh_test.sh
```

It checks clean master, renders one new job without upload, validates the exact
Studio export with the full deterministic media checks, then resumes precisely
that job for one private insert under the existing pending/confirmed ledger.
It persists the trial ID at `state/private-test.json` before generation.
Reruns use that ID; a stopped pre-export job holds for inspection. Never clear
the trial ID or a pending receipt to force a retry. Do not run this command in the
agent runner or before the Chief authorizes a live private trial. The ordinary
signed-review gate still applies outside this explicit private test path.
