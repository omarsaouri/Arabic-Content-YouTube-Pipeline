#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Strip inherited provider credentials before dirname or any other child process.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
# --- Explicit environment (cron/launchd don't source your shell rc files) ---
source "$PROJECT_DIR/scripts/toolchain.sh"
caller_toolchain="$TOOLCHAIN"
export TOOLCHAIN
source "$PROJECT_DIR/scripts/command_path.sh"
export PYTHONIOENCODING=utf-8          # Arabic in logs on a cp1252 console
# An explicit skip or invalid visibility from the caller must never be overridden.
if [ "${SKIP_UPLOAD+x}" = x ]; then caller_skip="$SKIP_UPLOAD"; fi
if [ "${PRIVACY_STATUS+x}" = x ]; then caller_privacy="$PRIVACY_STATUS"; fi
[ -f .env ] && { set -a; . ./.env; set +a; }
# .env may define provider keys; none may reach mkdir, Python or later stages.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
TOOLCHAIN="$caller_toolchain"
source "$PROJECT_DIR/scripts/toolchain.sh"
source "$PROJECT_DIR/scripts/command_path.sh"
if [ "${caller_skip+x}" = x ]; then export SKIP_UPLOAD="$caller_skip"; fi
if [ "${caller_privacy+x}" = x ]; then export PRIVACY_STATUS="$caller_privacy"; fi

PYTHON="$TOOLCHAIN/bin/python"
[ -x "$PYTHON" ] || { echo "FAIL: project Python missing; run scripts/setup.sh" >&2; exit 1; }
# A hub night runs this file once per stage; its first stage makes the setup check. The check
# runs unit tests, which must never reach the real hub.
[[ "$*" == "--until "* && "$*" != "--until setup" ]] ||
    HUB="" "$PROJECT_DIR/scripts/doctor.sh" --offline || {
    if [ -z "${HUB_RUN:-}" ] && [ -n "${NTFY_WEBHOOK_URL:-}" ] && [ "${SKIP_UPLOAD:-0}" != 1 ]; then
        printf 'url = "%s"\n' "$NTFY_WEBHOOK_URL" | curl -fsS --max-time 15 -K - \
            -H "Title: Video run failed" -d "The setup check failed before the run started." >/dev/null 2>&1 || true
    fi
    exit 1
}

mkdir -p logs state
exec "$PYTHON" scripts/core/jobs.py "$@" 9>&2 2>>"logs/$(date +%F).log"
