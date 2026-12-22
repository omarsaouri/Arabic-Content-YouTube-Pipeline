#!/usr/bin/env bash
# One explicit, private Mac trial. Run only after this tested branch is on master.
set -Eeuo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"
if [ "$(git branch --show-current)" != master ] || ! git diff --quiet || ! git diff --cached --quiet; then
    echo 'FAIL: private trial requires clean tested master' >&2
    exit 2
fi
if [ "${PRIVACY_STATUS:-private}" != private ] || [ "${SKIP_UPLOAD:-0}" != 0 ]; then
    echo 'FAIL: private trial requires private visibility and upload enabled' >&2
    exit 2
fi
mkdir -p state
receipt="$(mktemp state/private-test.XXXXXXXX)"
trap 'rm -f "$receipt"' EXIT
# First render without an upload. A fresh job ID is printed before generation.
if ! PRIVATE_TEST_AUTO_REVIEW=0 SKIP_UPLOAD=1 PRIVACY_STATUS=private ./run_pipeline.sh >"$receipt"; then
    cat "$receipt" >&2
    echo 'FAIL: fresh job did not export; inspect its log and leave it for diagnosis' >&2
    exit 1
fi
job="$(sed -n 's/^JOB_CREATED: \([A-Za-z0-9_-]*\)$/\1/p' "$receipt")"
if [ -z "$job" ] || [ "$(printf '%s\n' "$job" | wc -l | tr -d ' ')" != 1 ]; then
    echo 'FAIL: cannot identify the exact fresh job' >&2
    exit 1
fi
export TOOLCHAIN="${TOOLCHAIN:-$PROJECT_DIR/.toolchain}"
TOOLCHAIN="${TOOLCHAIN%/bin}"
export PATH="$TOOLCHAIN/bin:$PATH"
"$TOOLCHAIN/bin/python" - "$job" <<'PY'
import json
from pathlib import Path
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
# The uploader persists intent before its one insert. A pending receipt blocks
# this and future jobs until reconciled; never clear it to force a retry.
PRIVATE_TEST_AUTO_REVIEW=1 PRIVATE_TEST_JOB="$job" SKIP_UPLOAD=0 PRIVACY_STATUS=private \
    ./run_pipeline.sh --resume "$job"
