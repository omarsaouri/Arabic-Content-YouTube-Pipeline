# Arabic Content Pipeline — agent instructions

`hustle-hub-prompt.md` in the main checkout holds the owner's settled decisions
(D1-D21) and phases. Paperclip and its OMA missions are retired. Keep this file
stable. Order prompts as fixed rules, project rules, task, then changing data.

## Setup and checks

Work from this checkout. Use only its pinned `.toolchain/`; never use system
Python, Homebrew paths or another project's environment. Before project work,
in each new worktree, and before production, run:

```sh
./scripts/setup.sh
./scripts/doctor.sh --offline
scripts/py -m unittest discover -s tests -v
SKIP_UPLOAD=1 PRIVACY_STATUS=private ./run_pipeline.sh --prepare-only
```

Check folder read/write, tool versions, package imports, required network and
login access, then one small end-to-end output before feature work. The runner
cannot perform authenticated live uploads. Keep credentials out of the repo.

When a check fails: read its exact error; search the matching part of
`docs/repair-playbook.md`; try setup and doctor; install a missing tool in this
project or use an equivalent in the runner; move only an impossible step to the
owner's Mac job. Try each fix once, at most three approaches. Never disable the
sandbox, use sudo in the runner, copy credentials, weaken tests or fake proof.
Record a fixed problem and its doctor check in the playbook.

## Production gates

- `scripts/stages.sh` defines the stage order. All model calls go through
  `scripts/core/models.py`; shared settings live in `scripts/core/config.py`.
- Verify each stage before wiring the next. Keep idea generation's candidate,
  critic and hard-floor checks. A failed quality gate stops the run.
- Fail loudly on model, image, voice, render and upload errors. Bound retries.
  Use project-local Python and raw ffmpeg. Keep scripts safe to rerun.
- Scripts import each other by plain name, so file names are unique across the
  folders. Run one by hand with `scripts/py scripts/FOLDER/NAME.py`.
- Never commit secrets. Check `git status` before commits. Every upload is private.
  Only `release/publish.py` makes a video public: the owner made this automatic on
  2 January 2027 (best-judged video, Tuesday and Friday). Never alter other
  historical uploads without separate authorization.
- Work on a branch in a worktree under `.worktrees/`. Merge to master only after
  the tests and doctor pass, and never from 01:30 until the nightly run ends.
- Private uploads need the measured checks in `export_checks.py`. Any other
  visibility needs the signed review and the owner's approval.
- The hub (`~/Coding/hustle-hub`, `projects/arabic`) runs each night as stages:
  `run_pipeline.sh --until STAGE` continues `jobs/hub-<date>`. When `HUB` is set, its
  `ask` and `images` make every model call except the voice, which calls OpenAI itself but
  counts in the hub's spending ledger. Exit code 75 means "wait, run again".
- Preserve the locked job's scoped Mac sleep protection. Runner agents never
  change machine power settings. No live upload belongs in the runner.

## Context and output

Keep each task's working note at 20 lines or fewer: goal, confirmed facts,
decisions, files in scope, open problem and next step. Save raw logs and test
output to files; share only paths and useful lines. Keep handovers to 15 lines.
Do not drop decisions, unresolved bugs or exact errors. Start a new task for a
new goal. Use `.toolchain/bin/rtk` for concise command output; bypass it when
the error needs full output. Keep telemetry and global installs off.

## Where details live

- `README.md`: overview, commands and the map of `scripts/`.
- `docs/repair-playbook.md`: repair symptoms and exact fixes. Search first.
- `docs/pre-upload-review.md`: signed review for uploads that are not private.
- `docs/visual-plan.md`: format of a visual plan supplied by hand.
- `docs/improvement-plan.md`: research behind the idea, script and caption rules.
- Older build notes were removed on 27 December 2026; they are in git history.
