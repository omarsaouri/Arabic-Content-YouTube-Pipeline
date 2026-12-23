# OMA-18 engineering handoff

Candidate branch `oma-18/automated-private` starts at `b7e21ba` in
`.worktrees/oma-18`. It leaves master edits, jobs, state, YouTube, and schedule
untouched. No real full run, service login, remote push, deployment or merge
was attempted.

The fresh script/timeline path now builds a Commons visual plan when no exact
reviewed package or explicit plan exists. Four archive files per segment make
ten timed full/detail shots. Place and event-year evidence reject wrong city
and date matches, including a London 2021 photo for Jeddah 2009. Rights, size, relevance, image bytes, hash and
uniqueness checks fail before rendering. Existing visual, Studio, duplicate,
private-only and independent-review gates remain. The private Mac command is
`./scripts/private_fresh_test.sh` from clean tested master after Chief approval;
it persists one trial ID in `state/private-test.json` before generation,
renders first with no upload, checks the exact export, and resumes only that
job for private insert. Reruns use that ID. A stopped pre-export job holds for
inspection; a pending insert remains a hard reconciliation hold.

Offline verification uses mocked Commons and transport boundaries, actual Pillow
image decoding, the full visual validator, and a one-second 30-frame real ffmpeg
crop render. The existing full test suite includes the 20-second real Arabic
render and mocked private upload/duplicate checks. These tests cannot prove a
real Commons query will return four suitable files for each future prompt, or
that Commons metadata alone establishes visual relevance, rights, historical
claims or safety. The private Mac output and its human review remain a separate
gate. The OMA-2 revision 3 plan was not visible to this assignee through
Paperclip; this candidate follows the current OMA-18 task brief and repo rules.

Exact verification commands and results from this worktree:

```sh
TOOLCHAIN=/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin ./scripts/doctor.sh --offline
TOOLCHAIN=/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin ./scripts/setup.sh
bash -n run_pipeline.sh scripts/private_fresh_test.sh scripts/doctor.sh scripts/toolchain.sh scripts/setup.sh scripts/stages.sh
PYTHONPATH="$PWD/scripts" PATH=/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin:/usr/bin:/bin /Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin/python -m unittest discover -s tests -q
./scripts/private_fresh_test.sh # from this non-master branch: expected exit 2 before a job
git diff --check
```

Doctor and syntax checks passed; the latest full suite passed 85 tests in
20.902 seconds. The
non-master launcher rejection returned 2 without creating a job. Git's diff
check passed. The Mac CLI discovery check found no `claude`, `codex`,
`antigravity`, `gemini`, or `gh` command on the runner PATH; no login was tried.

Chief's return is covered by regression fixtures for London 2021 versus
Jeddah 2009, fewer than four qualifying archive images, and the actual shell
wrapper in a clean-master fixture. The wrapper tests successful rerun, an
interruption before job creation, an interruption before export, a pending
insert, and a failed exact-export check. The fixture asserts that the wrapper
and mocked stages receive the same project Python and that a retry never
creates a second insert. External generation and upload boundaries are mocked.
The resolver fixture and doctor both check the master project root; the
worktree doctor reports the same shared prefix.
Worktree setup with the shared `/bin` path exited successfully after doctor,
without reinstalling or changing the shared prefix.

Second Chief review correction: fresh generated scripts now require an explicit
`visual_evidence` subject, named place and event year per segment. Script
validation rejects generic settings and the ambiguous “Sunset over fortress”
prompt before narration. Archive candidates must identify that subject and
place independently in both file title and description, with an exact event
year from 1000–2099 when supplied. A 1531 Lisbon earthquake cannot serve 1755;
a Marrakesh skyline cannot serve a flood. Positive Lisbon 1755 earthquake and
Marrakesh 2023 flood fixtures each create a complete 80-shot package; altered
place, subject, year, rights or asset count holds without publishing a plan.
This conservative match may pause a genuine story when Commons metadata is
sparse. In that case, a human-reviewed exact-script package remains the
existing recovery path. The latest test count and commit are reported in the
task completion note.

Third Chief review correction: complete place matching rejects “Lisbon Falls”
for Lisbon, and year extraction detects `1531_version` beside the expected
1755 date. Positive single and multiword place fixtures, including New York,
still build full 80-shot plans. Doctor includes both regressions. The latest
full suite count is reported in the task completion note.

Fourth Chief review correction: the Commons `Credit` field is required and
kept separately from `Artist` through the visual plan, attribution JSON and
Studio description. Missing credit holds package creation. Place matching
rejects lowercase or mixed-case geographic suffixes such as `Lisbon falls`
while accepting ordinary descriptive prose after Lisbon. Doctor and the
isolated Commons fixture cover these regressions. The current full-suite
result and commit are reported in the task completion note.

Rollback before merge: delete this worktree/branch after preserving the commit
reference. After merge: revert the OMA-18 commits in reverse order, leaving job directories,
review artifacts and upload ledger untouched. Never erase a pending/confirmed
receipt or change historical uploads.
