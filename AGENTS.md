# Arabic Content Pipeline — agent instructions

Read the active OMA-2 mission and the current task before work. They hold changing
account, model, session, budget and launch decisions. Keep this file stable.
Order prompts as fixed rules, project rules, task, then changing data.

## Setup and checks

Work from this checkout. Use only its pinned `.toolchain/`; never use system
Python, Homebrew paths or another project's environment. Before project work,
in each new worktree, and before production, run:

```sh
./scripts/setup.sh
./scripts/doctor.sh --offline
PATH="$PWD/.toolchain/bin:$PATH" PYTHONPATH="$PWD/scripts" \
  .toolchain/bin/python -m unittest discover -s tests -v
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

- `Plan.md` defines the pipeline architecture and stage order. Search it for
  the relevant section rather than loading the whole document by default.
- Verify each stage before wiring the next. Keep idea generation's candidate,
  critic and hard-floor checks. A failed quality gate stops the run.
- Fail loudly on model, image, voice, render and upload errors. Bound retries.
  Use project-local Python and raw ffmpeg. Keep scripts safe to rerun.
- Never commit secrets. Check `git status` before commits. No public upload
  until the owner writes exactly "approved for launch"; never alter historical
  uploads without separate authorization.
- Do not restore the production schedule until a full private run and actual
  result review pass. Only the Pipeline Engineer merges tested work to master
  with Chief authorization. Follow the mission's deployment blackout.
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

- `Plan.md`: architecture and stage design.
- `docs/project-agent-reference.md`: detailed historical build and review
  guidance; active mission and this file supersede conflicting old policy.
- `docs/repair-playbook.md`: repair symptoms and exact fixes. Search first.
- `docs/pre-upload-review.md`: private media review and upload checks.
- `docs/oma-18-private-visuals.md`: explicit private-trial procedure.
- Active Paperclip task and OMA-2 mission: changing schedules, models, accounts,
  cost controls, permissions and current handover.
