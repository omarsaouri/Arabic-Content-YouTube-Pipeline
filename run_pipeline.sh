#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Strip inherited provider credentials before dirname or any other child process.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
# --- Explicit environment (cron/launchd don't source your shell rc files) ---
export PATH="$HOME/.nvm/versions/node/v20.19.3/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export PYTHONIOENCODING=utf-8          # Arabic in logs on a cp1252 console
# An explicit skip or invalid visibility from the caller must never be overridden.
if [ "${SKIP_UPLOAD+x}" = x ]; then caller_skip="$SKIP_UPLOAD"; fi
if [ "${PRIVACY_STATUS+x}" = x ]; then caller_privacy="$PRIVACY_STATUS"; fi
[ -f .env ] && { set -a; . ./.env; set +a; }
# .env may define provider keys; none may reach mkdir, Python or later stages.
unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GEMINI_API_KEY GOOGLE_API_KEY
if [ "${caller_skip+x}" = x ]; then export SKIP_UPLOAD="$caller_skip"; fi
if [ "${caller_privacy+x}" = x ]; then export PRIVACY_STATUS="$caller_privacy"; fi

# Prefer the project venv; the pinned deps live there, not in the system python.
PYTHON="$PROJECT_DIR/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$PROJECT_DIR/.venv/Scripts/python.exe"   # Windows layout
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || command -v python)"

mkdir -p logs state
exec "$PYTHON" scripts/jobs.py "$@" 2>>"logs/$(date +%F).log"
