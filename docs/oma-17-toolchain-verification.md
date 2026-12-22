# OMA-17 clean toolchain and synthetic media verification

Candidate branch: `oma-17/toolchain-verification`, forked at `f22426f` from
`oma-17/offline-integration`. All work stayed in `.worktrees/oma-17-toolchain`.
The existing master edit, jobs, upload ledger, scheduler and remote were not
changed. This is a candidate for Chief review, not a merge or live run.

## Clean worktree setup

Initial state after `git worktree add`: no `.toolchain`, no
`.toolchain-bootstrap`. The first `scripts/setup.sh` exited 1. Micromamba 2.5.0
downloaded and solved but tried the inherited home: exact errors were
`Could not open lockfile '/Users/omarsaouri/.mamba/pkgs/pkgs.lock'` and
`failed to determine attributes for the specified path: Operation not permitted
["/Users/omarsaouri/.conda/environments.txt"]`. Scoping HOME, cache and
MAMBA_ROOT_PREFIX to this worktree fixed that error. The next run installed
93 conda packages and all direct Python requirements but doctor exited 1 with
`FAIL: ffmpeg libass missing; rerun scripts/setup.sh with conda-forge`.
That was a false check: ffmpeg names its library-backed filter `ass`. The
doctor check now queries `ass` and separate encoders. Subsequent setup runs
exited 0 twice; the second printed `Requirement already satisfied` for the
pinned packages. `scripts/doctor.sh --offline` exited 0. A missing-prefix
negative check exited 1 and named all four missing executables.

The exact installed tool output was micromamba 2.5.0, Python 3.12.16, pip
25.3, ffmpeg 7.1.1 and ffprobe 7.1.1. Doctor reported imports and matching
pins for edge-tts 7.3.1, Pillow 12.3.0, requests 2.34.2,
google-api-python-client 2.198.0, google-auth 2.56.3,
google-auth-oauthlib 1.4.0 and truststore 0.10.4. It confirmed Pillow RAQM,
the `ass` filter, libx264 and AAC. This run used no system Python or ffmpeg.

Commands from this worktree:

```sh
./scripts/setup.sh
./scripts/setup.sh
./scripts/doctor.sh --offline
TOOLCHAIN="$PWD/.toolchain" PATH="$PWD/.toolchain/bin:/usr/bin:/bin" \
  .toolchain/bin/python scripts/render_smoke.py
TOOLCHAIN="$PWD/.toolchain" PATH="$PWD/.toolchain/bin:/usr/bin:/bin" \
  PYTHONPATH="$PWD/scripts" .toolchain/bin/python -m unittest discover -s tests -v
bash -n run_pipeline.sh scripts/setup.sh scripts/doctor.sh scripts/stages.sh
git diff --check
```

## Actual 20-second diagnostic

`scripts/render_smoke.py` created an isolated synthetic video and actual
burned-in Arabic caption at
`.toolchain-bootstrap/smoke/arabic-20s.mp4`. The synthetic manifest says
`test_only: true` and `privacy: private`. ffprobe counted **500 frames** at
**20.0 seconds**, 1920×1080 with video and audio; full decode passed. A frame
at one second showed correctly joined `أرض الحكايات` near the bottom; the
measured caption bounds were `[858, 930, 1062, 978]`. The exact video SHA-256
was `19b4d75d24bc58f0378135478e005eca41ab4565ed1310767c2b277bc164a01e`.
The test probes the actual file on rerun, rejecting changed video, changed
captions, `privacy: public` and an absent explicit test flag. The suite also
tests the production upload's private-only body and no-duplicate recovery.
This synthetic diagnostic never calls YouTube.

The private test upload path is explicitly scoped to a completed export:
`PRIVATE_TEST_AUTO_REVIEW=1`, `PRIVATE_TEST_JOB` equal to `--resume`'s exact
job name, `PRIVACY_STATUS=private`, `SKIP_UPLOAD=0`. It calls the existing
`export_checks.check_export` on the actual Studio video before any new insert;
ordinary uploads still require the independent signature. Offline tests
exercise the bypass only in that scope, plus wrong-job, failed-measurement,
tampered-export and public-visibility rejection. No automated test upload
occurred in this runner.

The first suite after the launcher edit ran 68 tests and had one fixture
assertion failure because it expected the removed `.local/bin/mkdir` path.
After correcting that expectation and adding the exact private test path,
the full suite ran **71 tests, 0 failures, 0 skips**, exit 0. The initial
setup and test failures remain recorded in
`.toolchain-bootstrap/*.log` in this local ignored worktree and in the repair
playbook.

## Boundaries and next step

The 20-second synthetic file proves local render, Arabic font, media probe and
private-test rejection behavior. It is not the full 420–600 second licensed
story, independent review, signed production review, actual private YouTube
receipt, or owner inspection. The production uploader still requires the
independent signature. Chief should review this branch and its exact commit,
then coordinate the authorized full private Mac run on tested master. Do not
merge, deploy or restore the 02:00 job before that actual result passes and the
blackout ends. Rollback: revert this candidate commit; retain jobs, reports,
ledgers and any pending private receipt rather than clearing upload state.
