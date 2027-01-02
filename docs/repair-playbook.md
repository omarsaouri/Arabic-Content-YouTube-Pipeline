# Project repair playbook

Run `scripts/doctor.sh --offline` at session start, in a new worktree, and
before a job. Rerun `scripts/setup.sh` once after diagnosing an error. Every
entry records the exact observed error where available; example messages are
marked as examples.

## Tool works in Terminal but not the runner

- Symptom: a command exists only in a shell outside this checkout.
- Error: example `command not found: ffmpeg`; no such runner error has been
  observed in this branch.
- Cause: the runner cannot rely on Homebrew or another environment.
- Remedy: run `scripts/setup.sh`; put this worktree's `.toolchain/bin` first on
  `PATH`. Never borrow tools from another project.
- Check: `scripts/doctor.sh --offline` reports tool paths under this worktree,
  Python 3.12 and ffmpeg 7.1.

## Mac private launcher misses subscription commands (observed, 23 Dec 2026)

- Symptom: the owner Mac can have subscription CLIs installed, but the private
  launcher cannot discover them when it starts from a noninteractive shell.
- Exact defect: both launchers set `PATH` to the project prefix, Node v24.24.0,
  `/usr/bin` and `/bin`; `~/.local/bin` and Node v20.19.3 were omitted while
  `models.py` executes `claude` and `codex` by name.
- Cause: launchd does not source interactive shell configuration, and the
  hardcoded launcher path covered only one of the known owner CLI locations.
- Fix: both entry points source `scripts/command_path.sh`, which keeps the
  project toolchain first and includes both known user CLI directories without
  Homebrew. The explicit private trial checks both commands before saving its
  job identity. It does not inspect credentials in the runner.
- Check: doctor reports the command path contract; launcher fixtures place
  `claude` and `codex` in separate user directories and prove a missing CLI
  leaves no trial identity or job call.

## Python package missing

- Symptom: import fails in a stage or test.
- Error: earlier offline baseline reported four import errors because Pillow
  was absent on system Python 3.9.6.
- Cause: the prior check ran without project dependencies.
- Remedy: list and pin the imported package in `requirements.txt`, then run
  `scripts/setup.sh` with project Python.
- Check: doctor imports every pinned direct package and checks exact versions.

## Model access denied

- Symptom: a configured project cannot use a model.
- Error: example `403, no access to model`; no such call was made in this
  offline task.
- Cause: the account/project lacks access to that model.
- Remedy: select a model the existing authorized account can use; never retry
  against the same denied capability or invent credentials.
- Check: verify the account capability in its authorized execution context;
  runner doctor cannot test live model access and reports no such claim.

## Login absent in the runner

- Symptom: a live stage asks for credentials inside the sandbox.
- Error: example `Login required`; no credentialed call was made in this task.
- Cause: runner isolation intentionally excludes browser and provider logins.
- Remedy: keep code, unit tests and local renders here; run the credentialed
  step only on the owner Mac or restored Mac job.
- Check: runner doctor verifies local tools; the owner separately verifies a
  private full run and its actual result.

## Agent stops overnight

- Symptom: scheduled or agent work pauses unexpectedly.
- Error: no exact error observed in this task.
- Cause to investigate: Mac sleep or an explicit sleep script.
- Remedy: inspect scheduler and power logs; correct the cause without changing
  machine-wide settings from the runner.
- Check: observed wake and completed job in scheduler logs.

## Closed-lid protection lost during job isolation (observed, 23 Dec 2026)

- Symptom: the isolated job stage has `caffeinate` but no temporary
  `SleepDisabled` protection, so a closed Mac lid may suspend it.
- Exact regression: `db48e89` used `sudo -n pmset -a disablesleep 1` with
  restoration to 0; `d2041ea` removed both calls while retaining only
  `caffeinate -i -d -m -s -w $$`.
- Cause: the launcher refactor moved stages into `scripts/stages.sh` without
  carrying over the existing scoped Mac power behavior.
- Fix: after the single-run lock, read the prior value; enable only from off
  using the existing noninteractive Mac facility; on EXIT restore only a
  change made by this run. Log restoration failures and preserve the stage
  failure status. Unknown state or denial continues on caffeinate with lid open.
  No agent runs sudo in the runner and no path calls `pmset sleepnow`.
- Check: doctor parses the stage shell and rejects forced sleep. Isolated
  stubs cover baseline on/off/unknown, denial, normal completion, stage
  failure, restore failure and TERM with exact power-call counts. An owner Mac
  heartbeat is still required to prove closed-lid behavior on hardware.

## Work paused by budget

- Symptom: work stops despite remaining monthly allowance.
- Error: no exact error observed in this task.
- Cause to investigate: lifetime and monthly limits differ.
- Remedy: Chief tells owner the one setting to change; never bypass a limit.
- Check: inspect the actual platform limits and charge ledger before further
  spending.

## Micromamba writes outside the sandbox (observed, 22 Dec 2026)

- Symptom: clean worktree setup downloads micromamba and solves packages but
  cannot create the conda prefix.
- Exact errors: `Could not open lockfile '/Users/omarsaouri/.mamba/pkgs/pkgs.lock'`
  and `failed to determine attributes for the specified path: Operation not
  permitted ["/Users/omarsaouri/.conda/environments.txt"]`.
- Cause: micromamba used the inherited home for cache and conda metadata even
  with `MAMBA_ROOT_PREFIX` set.
- Fix: `setup.sh` scopes `HOME`, `XDG_CACHE_HOME` and `MAMBA_ROOT_PREFIX` to
  ignored directories inside the worktree for its conda create call.
- Check: in a new worktree with no `.toolchain`, run setup; then run it again
  and doctor. Confirm no `.mamba` or `.conda` access error.

## Capability check used the library name instead of filter name (observed)

- Symptom: doctor failed after successful conda and pip installation.
- Exact error: `FAIL: ffmpeg libass missing; rerun scripts/setup.sh with conda-forge`.
- Cause: ffmpeg lists the libass renderer as the `ass` filter, not `libass`.
- Fix: doctor checks the `ass` filter and checks `libx264` and `aac` encoders
  separately.
- Check: `ffmpeg -hide_banner -filters` lists `ass`; doctor returns PASS.

## Launcher fixture expected the removed user-bin path (observed)

- Symptom: one suite assertion failed after the launcher stopped searching
  `.local/bin` and `.venv/bin`.
- Exact error: `AssertionError: 'dirname\ndoctor\npython\n' !=
  'dirname\ndoctor\nmkdir\npython\n'`.
- Cause: the fixture still expected the obsolete user-bin `mkdir` shim to run.
- Fix: update the fixture to expect only `dirname`, doctor, and project Python.
- Check: the entire 71-test offline suite passes with project Python; doctor
  separately requires the project Python, pip, ffmpeg and ffprobe paths.

## System shasum cannot load Perl in the runner (observed)

- Symptom: checking the synthetic video's hash with `shasum -a 256` failed.
- Exact error: `Library not loaded: /System/Library/Perl/5.34/darwin-thread-multi-2level/CORE/libperl.dylib` and `blocked by sandbox`.
- Cause: system `shasum` depends on a Perl library outside runner access.
- Fix: calculate SHA-256 with the pinned project Python `hashlib`, as the
  synthetic verifier already does. No sandbox or system change is needed.
- Check: `scripts/video/render_smoke.py --verify` rehashes the real video and checks
  its exact manifest hash; doctor ensures project Python is present.

## Shared toolchain passed as bin path (observed, 22 Dec 2026)

- Symptom: doctor fails in a new worktree even though the shared tools exist.
- Exact error reported by Chief: `TOOLCHAIN=/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin` caused doctor to inspect `.toolchain/bin/bin/python`.
- Cause: the previous launcher and doctor treated every TOOLCHAIN value as a prefix, including an already supplied `bin` directory, and restricted it to the worktree.
- Fix: normalize one trailing `/bin`, select the shared project prefix first, and use a local worktree prefix only when shared Python is inaccessible. Keep accepted paths exact.
- Check: `TOOLCHAIN="$PROJECT_ROOT/.toolchain/bin" ./scripts/doctor.sh --offline` reports the shared Python, pip, ffmpeg and ffprobe paths with one `/bin` and exits zero.
- Follow-up cause: worktree-relative `../..` on master selected a prefix outside
  the project. `scripts/toolchain.sh` now resolves master to itself and a nested
  worktree to the repository root. Doctor, launcher and private wrapper source
  the same resolver; the wrapper's project Python persists the trial ID.
- Follow-up check: isolated clean-master launcher tests pass with a project
  Python and preserve one trial ID through interruptions and reruns.
- Setup check: `TOOLCHAIN="$PROJECT_ROOT/.toolchain/bin" ./scripts/setup.sh`
  in a worktree validates the shared prefix without pip writes. When the
  shared Python is inaccessible, setup builds a local prefix and runs doctor.

## Shared pip version drift (observed, 22 Dec 2026)

- Symptom: the same doctor run initially failed on pip despite imports and media tools passing.
- Exact error: `FAIL: pip 25.3 required (pip 26.3.1 from .../.toolchain/lib/python3.12/site-packages/pip ...)`.
- Cause: the shared prefix changed while a separate worktree was in use. The branch did not modify it.
- Fix: doctor accepts the two observed tested pip versions, 25.3 and 26.3.1; setup still pins a clean local install to 25.3. Do not mutate the concurrent shared prefix to downgrade pip.
- Check: doctor reports the actual version and all direct imports; the full project test suite still passes.

## Archive search matched unrelated events (observed, 22 Dec 2026)

- Symptom: a Commons result with a shared generic word or location passed an
  automatic visual search for a different event.
- Exact examples: “Lisbon earthquake 1531” passed for 1755, “Marrakesh skyline
  2023” passed for a flood, and “Sunset over Lisbon fortress” passed when the
  prompt gave no real named place.
- Cause: implicit prompt parsing treated capitalization as a place, checked
  only years 1800–2099 and allowed place/year to substitute for event evidence.
- Fix: new scripts declare subject, named place and exact year separately;
  validation requires the explicit `<subject> in <place>` phrase. Both Commons
  title and description must state subject/place/year independently. Old scripts
  need a reviewed manual package; insufficient automatic evidence holds.
- Check: `doctor.sh --offline` runs these query regressions, and
  `tests/test_fetch_licensed_visuals.py` exercises positive 1755/2023 packages
  plus mismatched subject, place, date and too few assets.

## Place suffix and underscore year were missed (observed, 22 Dec 2026)

- Symptom: an image for a different named location or an earlier event date
  passed the metadata filter.
- Exact examples: `Earthquake in Lisbon Falls 1755` passed for Lisbon, and
  `Earthquake in Lisbon 1755 (1531_version)` passed for the 1755 event.
- Cause: a substring check accepted Lisbon before a second capitalized place
  token; regex `\b` did not see a boundary between `1531` and `_version`.
- Fix: require the complete place after a location preposition, including
  multiword names, and extract dates using digit boundaries rather than `\b`.
- Check: doctor rejects both bad prompts and accepts New York; the visual
  fixture rejects both bad metadata records and builds complete plans for
  Lisbon, New York and Marrakesh examples.

## Commons credit was replaced and lowercase place suffix passed (observed, 22 Dec 2026)

- Symptom: a Commons file's `Credit` value `Archive Photographer / Commons`
  became only `Archive Photographer` in the visual plan and Studio description;
  removing `Credit` still produced a candidate. `Lisbon falls` also passed as
  Lisbon when its suffix began lowercase.
- Exact review failures: `candidate()` returned the artist despite a missing
  `Credit`, and returned a candidate for `Earthquake in Lisbon falls 1755`.
- Cause: candidate assigned `credit = artist`; place matching treated all
  lowercase trailing words as descriptive prose.
- Fix: require the supplied Commons `Credit` field and carry it separately from
  `Artist`; reject known geographic suffixes independent of case while allowing
  ordinary lowercase prose such as `Lisbon during 1755`.
- Check: doctor asserts credit preservation and missing-credit rejection plus
  lowercase and mixed-case suffix rejection. The Commons fixture verifies the
  unchanged credit in the visual plan, attribution record and Studio export;
  missing credit yields no plan.

## Private trial interrupted before Studio export

- Symptom: Ctrl-C during an apparently idle model stage left the persisted job
  stuck at `FAIL: private trial … stopped before export`.
- Cause: the launcher treated any existing pre-export directory as unrecoverable,
  and stage progress went only to the daily log.
- Fix: rerun the same private launcher. Under the production lock it archives
  attempts without a saved idea or script in `state/abandoned/`, retries with the
  same job ID, or reuses saved work and resumes at the first unfinished stage.
  A saved failed critique still stops the job. Upload ledger entries and receipt
  files prohibit pre-export recovery. Stage START/DONE lines appear in both the
  terminal and the daily log.
- Check: `scripts/doctor.sh --offline` verifies receipt protection with fixtures.

## Script validation rejected every attempt without a reason (24 Dec 2026)

- Symptom: a private trial stopped after two script attempts.
- Exact error: `ValueError: script generation failed validation after 2 attempts`.
- Cause: the retry loop discarded each rejection, so the original validation
  reason is unknown. The prompt also omitted some archive-query constraints.
- Fix: log each rejection to the run log and launcher stderr, pass the latest
  error to the next attempt, cap attempts at three, and prompt for the existing
  subject, place and year rules. The validators remain unchanged.
- Check: `scripts/doctor.sh --offline` tests rejected and accepted fixtures
  without calling a model.

## Script judge stopped at the only eligible subscription's limit

- Symptom: a Claude-written script passed validation, then the judge reported
  `subscription_model_attempts_exhausted` after Codex hit its usage limit.
- Cause: the paid fallback required both subscriptions to hit their limits,
  even when the judge correctly excluded the writer's company.
- Fix: when every eligible subscription hits its limit, the text fallback uses
  the pinned OpenAI Responses model. Both Codex and the API are excluded for an
  OpenAI writer. The Mac uses a literal `OPENAI_API_KEY` assignment in its local
  `.env` and checks access to the pinned model before generation. The same
  current-month account snapshot in `state/model_usage.sqlite` remains required.
- Pricing: [GPT-5.4 standard rates](https://developers.openai.com/api/docs/models/gpt-5.4).
  The $0.81 reservation includes 8,192 output tokens and the uncached input
  ceiling. Settlement records exact usage cost including cached input and
  reasoning output tokens. Missing usage records an unknown charge and blocks
  further spending until reconciled. Account access errors before generation
  record no charge. Paid web search remains disabled pending a verified price
  ceiling, so research requests retain their subscription requirement.
- Check: `scripts/doctor.sh --offline` uses stubbed HTTPS and a temporary ledger
  for the judge, credential, cutoff and unknown-charge cases. Online
  `scripts/doctor.sh` checks access with a model metadata GET and sends no
  generation request. Fix a missing or rejected key in the local `.env`.
- If the judge reports `account_total_unverified`, record the verified OpenAI
  account total for the current calendar month before resuming the saved job.
- Rollback: revert the adapter commit through the normal tested merge process
  and retain the ledger, including open reservations and unknown charges.

## Claude fails every night until someone signs in (likely cause, 25 Dec 2026)

- Symptom: every run stops at the first `claude` call, exit 1. In Oct-Nov 2026
  stdout and stderr were both empty; 30 of 30 October runs failed.
- Likely cause, not proven: the subscription sign-in expired. `claude -p` prints
  "this sign-in ends between ..." when the date is near. The streak ended on
  7 November with no commit in between.
- Remedy: the owner runs `claude auth login`, then rerun the job.
- Check: `jobs/<job>/model_failures.jsonl` holds the exit code and redacted output.

## Commons search looks empty (observed, 25 Dec 2026)

- Symptom: no archive photos for famous subjects.
- Exact error: HTTP 200 with `cirrussearch-too-busy-error` in the body.
- Cause: the error body has no `query` key and was read as zero results.
- Fix: six attempts with backoff, then the segment uses generated scenes and
  the log says `Commons photos skipped`.

## Export check reports no visual change on a good video (observed, 25 Dec 2026)

- Exact error: `ValueError: Story segment has no substantial visual change`.
- Cause: ffmpeg's `fps` filter rounded sample times and returned one shot twice.
- Fix: select the exact middle frame of each planned moment.
- Check: `scripts/release/export_checks.py` passes on the job; a truly still segment fails.

## Paid OpenAI backup fails with "context manager protocol"

`http.client.HTTPSConnection` is not a context manager, so every paid call crashed
before 2026-12-26 while the unit tests passed on a fake that was one. Use
`contextlib.closing`. Check: `scripts/py scripts/core/openai_metered.py` in the main checkout
must print PASS (a free model lookup).

## Voice stage fails after three attempts (27 Dec 2026)

- Symptom: the run stops at `synthesize_audio.py` with `voice failed for <part>`.
- The log line before it says why. `speech differs from the script`: GPT-Live added,
  skipped or changed words. This happened in 2 of 32 test segments and passed on retry.
  `silent audio` and `implausible pace` are bad recordings. `session refused` or
  `WSServerHandshakeError` points to the key, its access or its balance.
- `SpendingUnavailable` means the monthly limit was reached.
- Remedy: run the job again. Finished parts are cached and are not paid for twice.
- Check: `python -m unittest tests.test_openai_voice`, then listen to `voiceover.mp3`.
