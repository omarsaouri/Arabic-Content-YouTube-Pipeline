#!/usr/bin/env bash
# One explicit private Mac trial. A rerun always uses the same persisted job.
set -Eeuo pipefail
umask 077
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"
source "$PROJECT_DIR/scripts/toolchain.sh"
source "$PROJECT_DIR/scripts/command_path.sh"
if [ "$(git branch --show-current)" != master ] || ! git diff --quiet || ! git diff --cached --quiet; then
    echo 'FAIL: private trial requires clean tested master' >&2
    exit 2
fi
if [ "${PRIVACY_STATUS:-private}" != private ] || [ "${SKIP_UPLOAD:-0}" != 0 ]; then
    echo 'FAIL: private trial requires private visibility and upload enabled' >&2
    exit 2
fi
PYTHON="$TOOLCHAIN/bin/python"
[ -x "$PYTHON" ] || { echo 'FAIL: project Python unavailable' >&2; exit 1; }
# Both CLIs are needed: the independent script judge excludes its writer.
# Fail before private_trial_state.py persists a new identity.
for cli in claude codex; do
    command -v "$cli" >/dev/null 2>&1 || {
        echo "FAIL: $cli CLI missing from Mac command PATH; install it in ~/.local/bin or the configured Node bin" >&2
        exit 1
    }
done
# Persist identity before launch. If interrupted, the next invocation reuses it.
job="$("$PYTHON" scripts/private_trial_state.py)"
receipt="$(mktemp state/private-test.XXXXXXXX)"
trap 'rm -f "$receipt"' EXIT
if [ ! -d "jobs/$job" ]; then
    if ! PRIVATE_TEST_AUTO_REVIEW=0 SKIP_UPLOAD=1 PRIVACY_STATUS=private \
            ./run_pipeline.sh --fresh-job "$job" >"$receipt"; then
        cat "$receipt" >&2
        echo "FAIL: private trial $job did not export; rerun retains this identity" >&2
        exit 1
    fi
    if [ "$(sed -n 's/^JOB_CREATED: \([A-Za-z0-9_-]*\)$/\1/p' "$receipt")" != "$job" ]; then
        echo "FAIL: fresh run did not confirm the persisted job $job" >&2
        exit 1
    fi
elif [ ! -d "jobs/$job/studio" ]; then
    echo "FAIL: private trial $job stopped before export; inspect it before any new trial" >&2
    exit 1
fi
"$PYTHON" - "$job" <<'PY'
import json
import sys
sys.path.insert(0, 'scripts')
from jobs import checked_job
from studio import verify
from export_checks import check_export
job = checked_job(sys.argv[1])
info = json.loads((job / 'studio/manifest.json').read_text(encoding='utf-8'))
if info['job'] != job.name or info['privacy'] != 'private':
    raise ValueError('Wrong job or nonprivate export')
verify(job / 'studio', info)
check_export(job, info)
print('Exact-job export checks passed:', job.name)
PY
printf 'PRIVATE_TEST_JOB=%s\n' "$job"
# Pending inserts require reconciliation. Confirmed inserts are recovered without
# a second insert by upload_youtube.py; state is never cleared automatically.
PRIVATE_TEST_AUTO_REVIEW=1 PRIVATE_TEST_JOB="$job" SKIP_UPLOAD=0 PRIVACY_STATUS=private \
    ./run_pipeline.sh --resume "$job"
