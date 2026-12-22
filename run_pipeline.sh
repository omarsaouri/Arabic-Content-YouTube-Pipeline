#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Strip inherited provider credentials before dirname or any other child process.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
# --- Explicit environment (cron/launchd don't source your shell rc files) ---
SHARED_TOOLCHAIN="$(cd "$PROJECT_DIR/../.." && pwd)/.toolchain"
TOOLCHAIN="${TOOLCHAIN:-$SHARED_TOOLCHAIN}"
TOOLCHAIN="${TOOLCHAIN%/bin}"
if [ ! -x "$TOOLCHAIN/bin/python" ] && [ -x "$PROJECT_DIR/.toolchain/bin/python" ]; then
    TOOLCHAIN="$PROJECT_DIR/.toolchain"
fi
case "$TOOLCHAIN" in
    "$SHARED_TOOLCHAIN"|"$PROJECT_DIR/.toolchain") ;;
    *) echo "FAIL: TOOLCHAIN must be the shared or local .toolchain prefix" >&2; exit 2 ;;
esac
export TOOLCHAIN PATH="$TOOLCHAIN/bin:$HOME/.nvm/versions/node/v24.24.0/bin:/usr/bin:/bin"
export PYTHONIOENCODING=utf-8          # Arabic in logs on a cp1252 console
# An explicit skip or invalid visibility from the caller must never be overridden.
if [ "${SKIP_UPLOAD+x}" = x ]; then caller_skip="$SKIP_UPLOAD"; fi
if [ "${PRIVACY_STATUS+x}" = x ]; then caller_privacy="$PRIVACY_STATUS"; fi
[ -f .env ] && { set -a; . ./.env; set +a; }
# .env may define provider keys; none may reach mkdir, Python or later stages.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
case "$TOOLCHAIN" in
    "$SHARED_TOOLCHAIN"|"$PROJECT_DIR/.toolchain") ;;
    *) echo "FAIL: TOOLCHAIN must be the shared or local .toolchain prefix" >&2; exit 2 ;;
esac
export PATH="$TOOLCHAIN/bin:$HOME/.nvm/versions/node/v24.24.0/bin:/usr/bin:/bin"
if [ "${caller_skip+x}" = x ]; then export SKIP_UPLOAD="$caller_skip"; fi
if [ "${caller_privacy+x}" = x ]; then export PRIVACY_STATUS="$caller_privacy"; fi

PYTHON="$TOOLCHAIN/bin/python"
[ -x "$PYTHON" ] || { echo "FAIL: project Python missing; run scripts/setup.sh" >&2; exit 1; }
"$PROJECT_DIR/scripts/doctor.sh" --offline || exit 1

mkdir -p logs state
exec "$PYTHON" scripts/jobs.py "$@" 2>>"logs/$(date +%F).log"
