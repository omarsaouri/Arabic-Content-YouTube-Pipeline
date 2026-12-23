# OMA-19 command discovery and integration evidence

The branch starts at reviewed OMA-18 commit `d2041ea`. Both launchers now use
`scripts/command_path.sh`: project Python and ffmpeg are first, system utilities
are next, then the known owner subscription CLI directories (`~/.local/bin`,
Node v24.24.0 and Node v20.19.3). Homebrew is absent. The private trial checks
for both `claude` and `codex` before `private_trial_state.py` creates an ID.
The script judge excludes its writer, so both CLIs must be discoverable.

Verification in this isolated worktree on 23 December 2026:

- Fresh `scripts/setup.sh` and a second run passed; `scripts/doctor.sh --offline`
  passed with pinned Python 3.12.16, ffmpeg 7.1.1 and required imports.
- `PYTHONPATH=scripts .toolchain/bin/python -m unittest discover -s tests -v`
  with the project toolchain first on `PATH` passed all 92 offline tests after
  Chief's sleep decision.
  Fixtures put each CLI in a separate owner directory and prove that a missing
  CLI leaves no persisted trial identity or job call. Rerun, interruption,
  pending insert and duplicate prevention fixtures passed.
- The 20-second synthetic Arabic export rendered and verified again: 500 frames,
  20.0 seconds, SHA-256
  `19b4d75d24bc58f0378135478e005eca41ab4565ed1310767c2b277bc164a01e`.
  This output is a local diagnostic, not a real private channel video.
- Shell syntax and Git whitespace checks passed. No live account, upload,
  scheduler, credentials or public release was used.

Initial integration hold: this isolated checkout has clean `master` at `db48e89`, whose
`run_pipeline.sh` uses `sudo -n pmset -a disablesleep 1` and restores it to 0.
The accepted `d2041ea` descendant moved orchestration into `scripts/stages.sh`
and removed that closed-lid override; it retains only `caffeinate`. A fast
forward would therefore preserve the old commit in history but **not** its
closed-lid sleep behavior. The task requires both history and semantics. The
branch required a Chief decision before integration. The separate local
master edit described in earlier handoffs is absent from this isolated checkout.

Chief's OMA-21 decision on 23 December authorizes a narrow restoration of the
existing Mac power behavior in the locked stage shell: read the prior state,
enable only from off, restore only this run's change once, preserve failure
status, and never force resleep. Isolated stubs cover the requested paths.
The source checkout and supervised Mac closed-lid heartbeat remain unverified
from this sandbox, so neither hardware proof nor source-master integration is
claimed here.

After tested integration, run exactly this command from a clean project master
on the owner Mac for the explicit private trial:

```sh
PRIVACY_STATUS=private SKIP_UPLOAD=0 ./scripts/private_fresh_test.sh
```

It has not been run here. It requires both CLIs to be installed and logged in
on that Mac. Rollback before integration: discard this branch. After any later
integration, revert its commit; preserve all `state/`, `jobs/` and upload
evidence rather than resetting a trial ID or retrying an uncertain insert.
