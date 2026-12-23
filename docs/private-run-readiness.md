# Private-run readiness (OMA-12, 22 December 2026)

This is an offline engineering review. No production run, insert, scheduler
change, merge, or credential access was performed. The main checkout has a
local edit to `run_pipeline.sh`; all changes here are on `oma-2/foundation`.

## Account routing and cost

`scripts/models.py` checks Claude's `claude.ai` Pro/Max status and Codex's
ChatGPT login before each text call. It strips API keys and endpoint overrides
from subprocess environments. A quota response moves work to the other verified
subscription on that call; the next call checks the preferred subscription
again, so reset returns there immediately. The script writer is excluded from
the script judge's provider choice. Exhausting both fails with a classified
error. The current runtime has neither subscription CLI, so login and model
quality have not been live-verified here.

`scripts/accounts.py` provides a shared SQLite accounting gate for the $150
OpenAI monthly cutoff in Africa/Casablanca calendar months. It accepts actual
setup, production and retry charges with stable event IDs; replay is idempotent.
An authoritative account total must be reconciled before reservations. Only
charges explicitly named as covered by a proven account snapshot stop adding
to that total. Replaying an unchanged snapshot never expands coverage. Each
possible API call needs a known maximum charge reserved under a write lock;
parallel callers cannot both spend the last allowance. Unknown charges and
unverified totals block further API spending. A charge above its reservation is
recorded and puts a durable spending hold in place until a newer account total
explicitly covers it. A settled event ID cannot be reserved again; an existing
reservation returns a distinct result so a concurrent caller cannot dispatch
the same API attempt twice. Unknown settlements retain their reserved ceiling,
so delayed pricing above it creates the same hold atomically. Ledger data is
ignored by Git.

The shared wrapper uses the ledger with a fake metered adapter in offline tests,
including both subscriptions reaching a limit and a subscription reset. The
actual script judge accepts an API writer and routes its verdict to Claude only;
it stops safely if Claude is unavailable. No
production adapter is registered. Paperclip's
managed agent connection is not an authenticated production Python adapter,
and this repo has no supported cost or usage feed. Therefore subscription
exhaustion stops the production model call. Do not route it through an extracted
Paperclip key or an arbitrary SDK. Before enabling an API fallback, obtain a
supported authenticated integration, verify the model and per-call upper bound,
import the account-wide actual total including setup and other agents' work,
and test settlement after success, error and ambiguous retry. Respect any
platform spend control separately; this local ledger cannot enforce spending
by processes that do not use it.

Antigravity's connection is not a verified media adapter in this runtime. There
is no `antigravity` or `gemini` executable and no image/voice operation in this
repo. Image generation remains Wikimedia first, then bounded Pollinations;
voice remains bounded edge-tts with ffprobe duration checks. These paths were
already implemented, but fixture tests cannot prove real image licenses,
availability, voice quality, or subscription media support. Do not assume an AI
account connection can generate either medium. A verified subscription media
adapter and real output checks are needed before changing the order.

## Private-run gates and recovery

**OMA-13 update:** Every new private insert now requires the independent,
signed, manifest-bound review described in [pre-upload-review.md](pre-upload-review.md).
This includes resumed exports. OMA-14 adds a ten-shot licensed visual plan
and renderer, but no real plan, verified render, trusted reviewer key or
production review exists yet, so the upload gate remains closed.
Confirmed private receipt recovery still avoids a second insert. Routine direct
push notifications from the stage shell were removed; Chief handles owner contact.

* Runtime needs Python 3.11+ with pinned `requirements.txt` packages and
  accessible `ffmpeg` and `ffprobe`. This runner exposes only Python 3.9.6,
  denies the project `.venv` interpreter, and has no media binaries or
  subscription CLIs on PATH. Its system Python also lacks `edge_tts`, Pillow,
  requests, Google API libraries and truststore. No live credential was copied
  into this worktree.
* `jobs.py` takes a nonblocking `state/production.lock` and creates a fresh
  `jobs/ID`; the stage shell inherits the lock. No global sleep setting is
  changed. The per-run `caffeinate` assertion does not establish closed-lid
  operation; that needs a supervised test on the production machine.
* Idea and script gates, Studio bundle hashes, `PRIVACY_STATUS=private`, and
  the upload ledger are covered by offline fixtures. A failed job remains for
  inspection. Upload intent is written as pending before insertion; an
  ambiguous result stops further inserts. A confirmed private receipt can be
  resumed without reinserting; an interrupted pre-export run starts fresh.
  External or manual uploads remain outside local duplicate detection.
* `SKIP_UPLOAD=1` is a live-generation path, not an offline test. It still
  needs model, media and network access. The full private run requires review
  of the actual video, voice, captions, imagery rights, Arabic facts, metadata,
  synthetic-media declaration and YouTube private receipt. Only after it passes
  may Chief consider restoring the 02:00 job. Never publish publicly without
  the owner's exact “approved for launch”.

## Offline checks and limitations

`bash -n run_pipeline.sh`, `bash -n scripts/stages.sh`, and
`PYTHONPATH=scripts python3 -m unittest discover -s tests -v` pass here (36
tests). Stage self-checks pass for idea, script, critique, upload and state.
Fixtures exercise failure/restart, lock contention, private-only insertion,
uncertain receipt, duplicate handling, account cutoff, unknown costs, stale
snapshot replay, overrun hold and concurrent reservations. They do not render
or upload a real video.

Rollback before production: revert the OMA-12 commits in reverse order on the
review branch.
After any deployment, retain `state/model_usage.sqlite`, `state/uploads.json`,
`state/topics_used.json` and all `jobs/` evidence; never reset an unknown or
pending charge/upload merely to retry. No scheduler change belongs to this
commit.
