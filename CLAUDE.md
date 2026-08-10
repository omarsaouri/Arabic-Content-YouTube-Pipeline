# CLAUDE.md — Arabic Content Pipeline

Instructions for Claude Code when working in this repository. Read this fully before writing or running anything.

## What this project is

A daily-cron pipeline that generates a topic about an Arab country, writes an MSA narration script, synthesizes voiceover, builds a 4×2 bubble-grid video with zoom-to-subtopic animation and karaoke captions, and publishes it to YouTube — fully unattended once running. Full stage-by-stage design, all code samples, and the mermaid diagrams are in `Plan.md` in this repo. **That file is the source of truth for architecture and code shape — implement from it, don't redesign around it.** This file (`CLAUDE.md`) governs *how* you build it: order of operations, safety gates, and things you must never do.

If `Plan.md` is missing from the repo, stop and ask the user for it before writing pipeline code — don't reconstruct the design from memory or improvise a different architecture.

## Hard constraints — never violate these

1. **No paid APIs, ever.** Every external call must be Claude Code CLI (already covered by the user's subscription), `edge-tts`, Pollinations.ai, Wikimedia Commons, or the YouTube Data API free quota. If a stage seems to need a paid service, stop and flag it — do not silently substitute a paid alternative or add a billing dependency.
2. **Never commit secrets.** `.env`, `secrets/youtube_token.json`, and anything else holding credentials must be in `.gitignore` from the very first commit, before any code that reads them exists. Verify `git status` doesn't show these files before every commit you make.
3. **YouTube uploads default to `privacyStatus: "private"`.** Never hardcode or default to `"public"`. Publishing to public must be an explicit, separate opt-in the user flips themselves after reviewing real output — see "Rollout gates" below. If you're not certain the user has explicitly asked for public uploads yet, keep it private.
4. **Never enable the cron/launchd schedule yourself.** Build and test the pipeline via manual runs only. Scheduling it to run unattended is the user's call to make once they've watched real output — present the crontab/launchd entry as instructions, don't install it.
5. **Respect quotas — don't retry-loop against them.** YouTube's `videos.insert` costs 1,600/10,000 daily units; the Claude CLI and edge-tts calls should have bounded retries (2-3 attempts, short backoff), never unbounded while-true retry loops. A failed run should fail loudly and stop, not hammer an API.
6. **No silent fallbacks that hide failures.** If image fetch, TTS, or a Claude CLI call fails, the pipeline must fail the run (non-zero exit, logged, notification fired) — never substitute placeholder content and continue as if nothing happened. A published video with broken captions or a missing bubble image is worse than a skipped day.
7. **Idempotent, safe-to-rerun scripts.** Every script should be safe to run twice in a row without corrupting state — write to temp files and rename, don't append blindly to files that could double-write, and `work/` gets wiped at the start of each run (not accumulated across runs).

## Build order

Implement and **manually verify each stage in isolation** before wiring it into the next. Do not write all seven stages and then start debugging — that makes failures hard to localize, and several of these stages (TTS timing, zoompan coordinates, ASS caption sync) are exactly the kind of thing that's cheap to verify individually and expensive to debug once composited.

1. **Scaffolding**: repo layout, `.gitignore`, `requirements.txt`, `.env.example`, `state/topics_used.json` seeded as `{"topics": []}`.
2. **Idea generation** (`generate_idea.py`): implement the 5-candidate-generate → adversarial-critic → hard-floor-filter flow from the plan doc. Test standalone: run it 3-5 times, read the output topics yourself, and confirm none of them are things you'd call common knowledge. Do not move on until this consistently produces topics you'd actually judge as niche/specific.
3. **Script generation** (`generate_script.py`): verify the JSON shape is always valid (exactly 8 subtopics, all required fields present) — add a schema check that raises clearly rather than passing malformed data downstream.
4. **Voiceover + timing** (`synthesize_audio.py`): verify `timeline.json` segment durations sum correctly and word timestamps are monotonically increasing. Listen to at least one full concatenated voiceover before trusting the timing math.
5. **Images** (`fetch_images.py`): verify the Wikimedia-first/Pollinations-fallback logic actually triggers both paths in testing (force a query that will fail Wikimedia to confirm the fallback works, don't just assume it does).
6. **Grid + zoom clips** (`build_grid.py`, `build_zoom_clips.py`): render the grid PNG and open it visually. Render one zoom clip and watch it — confirm the zoom target is actually centered on the right bubble, not off by a row/column (this is the most likely place for an off-by-one).
7. **Captions** (`build_captions.py`): open `captions.ass` and spot-check a few `Dialogue` lines against `timeline.json`'s word timestamps by hand before trusting the karaoke sync.
8. **Final render + upload** (`render_final.py`, `upload_youtube.py`): with `privacyStatus` forced to `"private"`, run the full pipeline end to end and watch the resulting video in full before writing the orchestration wrapper.
9. **Orchestration** (`run_pipeline.sh`): wire the verified stages together with logging, `nice`/`ionice`, and failure notification. Run it manually multiple times before touching a scheduler.
10. **Scheduling**: present the crontab/launchd instructions to the user; do not install them yourself unless explicitly asked to.

## Rollout gates (do not skip)

- **Stage gate**: don't proceed to the next numbered stage above until the current one has been manually inspected and looks correct — this is not optional busywork, it's how you catch a wrong zoompan coordinate before it's buried under five more layers of pipeline.
- **Private-by-default gate**: all end-to-end test runs upload as private/unlisted. Only change the default to public after the user has explicitly reviewed at least one real published (private-then-manually-reviewed) video and told you to flip it.
- **Cron gate**: the pipeline must be run manually and successfully at least a few times, on-demand, before any scheduler entry is installed. Flag this explicitly to the user rather than assuming "the code works, so schedule it."
- **Idea-quality gate**: the novelty/watchability hard floor in `generate_idea.py` (from the plan doc) must remain a code-level check, not just a prompt instruction — don't "simplify" it down to a single prompt during implementation for convenience. If a run produces zero viable candidates, that should surface as a distinct, loud failure mode (see plan doc §4.1), not a fallback to a weak topic.

## Coding standards

- Python 3.11+, type hints on function signatures, no bare `except:` — catch specific exceptions and log what failed and where.
- Every subprocess call (`claude`, `ffmpeg`) uses `check=True` (or explicit return-code handling) so failures propagate instead of silently producing empty/partial output files.
- Pin dependency versions in `requirements.txt` (already listed in the plan doc) — don't loosen pins for convenience, since `edge-tts` in particular wraps an unofficial API surface that can change shape.
- Keep the `ask_claude_json` CLI wrapper as the single choke point for talking to Claude — don't duplicate `subprocess.run(["claude", ...])` calls elsewhere.
- Config (voice name, canvas size, words-per-caption-line, etc.) belongs in constants at the top of each script or a shared `config.py` — not hardcoded inline in multiple places.
- Log meaningfully: each stage should print/log what it produced (topic chosen, duration synthesized, video ID uploaded) so `logs/YYYY-MM-DD.log` is enough to diagnose a failed run without re-running it.

## What not to do

- Don't add MoviePy or any heavier video framework "for convenience" — the plan deliberately uses raw ffmpeg for resource efficiency on a machine that isn't dedicated to this.
- Don't swap Wikimedia/Pollinations for a paid image API even if it'd produce nicer pictures.
- Don't collapse the generate/critic two-pass idea pipeline back into a single prompt "since it's simpler" — that was a deliberate design choice to fix a real quality problem, not incidental complexity.
- Don't have the pipeline auto-correct or auto-retry past a failed quality gate by loosening the gate — a failing gate should stop the run, not get bypassed.
- Don't write to `state/topics_used.json` or push to git anywhere except the single designated update step at the end of a successful run.

## Definition of done

The pipeline is ready to hand back to the user when: all 7 stages have been individually verified per the build order above, a full end-to-end manual run produces a video the user is satisfied with (grid layout, zoom timing, caption sync, voice quality, topic novelty), the upload defaults to private, secrets are gitignored and never appear in any commit, and the crontab/launchd entry has been presented as instructions rather than installed. At that point, tell the user explicitly what's been verified and what decision is theirs to make (flipping to public, installing the schedule) — don't make those calls for them.