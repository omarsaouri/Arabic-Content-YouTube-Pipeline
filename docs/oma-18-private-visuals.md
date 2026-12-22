# OMA-18 engineering handoff

Candidate branch `oma-18/automated-private` starts at `b7e21ba` in
`.worktrees/oma-18`. It leaves master edits, jobs, state, YouTube, and schedule
untouched. No real full run, service login, remote push, deployment or merge
was attempted.

The fresh script/timeline path now builds a Commons visual plan when no exact
reviewed package or explicit plan exists. Four archive files per segment make
ten timed full/detail shots. Rights, size, relevance, image bytes, hash and
uniqueness checks fail before rendering. Existing visual, Studio, duplicate,
private-only and independent-review gates remain. The private Mac command is
`./scripts/private_fresh_test.sh` from clean tested master after Chief approval;
it renders first with no upload, checks the exact export, and resumes only that
job for private insert. A pending insert remains a hard reconciliation hold.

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
bash -n run_pipeline.sh scripts/private_fresh_test.sh scripts/doctor.sh scripts/stages.sh
PYTHONPATH="$PWD/scripts" PATH=/Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin:/usr/bin:/bin /Users/omarsaouri/Coding/Arabic-Content-YouTube-Pipeline/.toolchain/bin/python -m unittest discover -s tests -q
./scripts/private_fresh_test.sh # from this non-master branch: expected exit 2 before a job
git diff --check
```

Doctor and syntax checks passed; 75 tests passed in 16.456 seconds. The
non-master launcher rejection returned 2 without creating a job. Git's diff
check passed. The Mac CLI discovery check found no `claude`, `codex`,
`antigravity`, `gemini`, or `gh` command on the runner PATH; no login was tried.

Rollback before merge: delete this worktree/branch after preserving the commit
reference. After merge: revert the OMA-18 commit, leaving job directories,
review artifacts and upload ledger untouched. Never erase a pending/confirmed
receipt or change historical uploads.
