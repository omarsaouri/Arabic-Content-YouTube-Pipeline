# OMA-17 offline integration verification

Candidate: `oma-17/offline-integration`, based on `9fee37a` from
`oma-16/script-narration-binding`. `d35e810` and `0a93566` are both ancestors of
`9fee37a`; no cherry-pick or merge was needed. The main checkout's local
`run_pipeline.sh` edit and untracked files were left alone. No production job,
credential, service, upload, scheduler, master, or remote was touched.

## Combined workflow exercised

The composed subprocess fixture in `tests/test_jobs.py` now starts with
`--prepare-only`, verifies a job-bound prepared record and no export, continues
the same job with `--continue-visual` and `SKIP_UPLOAD=1`, then resumes that
export. It uses actual idea, script, critique, input-binding, Studio,
review-gate, upload-ledger, and topic-state code. It replaces media production,
visual validation, and the YouTube transport with isolated fixtures. The first
resume has no independent review and cannot insert. A disposable test RSA key
signs exact-manifest fixture reports; two subsequent resumes produce one mocked
private insert and one topic-state entry. Separate tests exercise actual package
alignment and licensed ten-shot validation, altered script/narration/package,
invalid or stale review, pending and confirmed receipts, failed stage restart,
lock contention/release, and rerun deduplication.

The integration pass found one retry gap: a generated visual plan accepted a
missing reviewed `package.json` after initial installation. It now requires the
same package to remain and match its recorded hash. A missing package holds
before rendering; manually supplied plans remain supported under their existing
validation and independent review gates.

## Commands and environment

From this worktree:

```sh
git merge-base --is-ancestor d35e810 9fee37a
git merge-base --is-ancestor 0a93566 9fee37a
bash -n run_pipeline.sh scripts/stages.sh
PYTHONPATH="$PWD/.test-deps:$PWD/scripts" python3 -m unittest discover -s tests -v
```

Both ancestry checks and shell syntax passed. The first unmodified test run on
system Python 3.9.6 ran 42 tests and had 4 import errors because Pillow was
absent. For local offline verification only, Pillow 11.3.0 was installed under
the ignored `.test-deps` directory; a local `sitecustomize.py` supplied the
standard `Path.is_relative_to` method missing from Python 3.9. These temporary
test tools are not part of the candidate. The production requirements still
pin Python 3.11+ and Pillow 12.3.0. With the local compatibility tools, **62
tests passed, 0 failed, 0 skipped** in 38.291 seconds. This cannot replace a
run with the pinned runtime.

## Remaining live gates and safe next step

Fixtures cannot certify a real licensed story package, voice, frame timing,
caption display, independent Arabic/fact review, synthetic-media declaration,
YouTube receipt, or actual video. The installed production environment still
needs Python 3.11+, pinned dependencies, ffmpeg/ffprobe, verified account access,
a real reviewed package, an independent trusted reviewer key, and a full private
run inspected end to end. Chief should review this branch and obtain those
inputs before OMA-4. Do not restore the 02:00 job or merge/deploy until that
private result passes and the blackout period is over.

Rollback before deployment: revert the OMA-17 commit on the integration branch.
If later deployed, retain all job folders, review artifacts, and state/upload
ledgers; never clear a pending or confirmed receipt to force another insert.
