#!/usr/bin/env bash
# Daily unattended run. Every stage writes into work/, which is wiped first.
# -E matters: without it the ERR trap below is not inherited by run_step/run_ffmpeg,
# so a failing stage would exit silently with no log line and no notification.
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# --- Explicit environment (cron/launchd don't source your shell rc files) ---
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export PYTHONIOENCODING=utf-8          # Arabic in logs on a cp1252 console
[ -f .env ] && { set -a; . ./.env; set +a; }   # NTFY_WEBHOOK_URL, PRIVACY_STATUS, ...

# Prefer the project venv; the pinned deps live there, not in the system python.
PYTHON="$PROJECT_DIR/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$PROJECT_DIR/.venv/Scripts/python.exe"   # Windows layout
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || command -v python)"

DATE_TAG="$(date +%F)"
LOG="logs/${DATE_TAG}.log"
mkdir -p logs state
rm -rf work && mkdir -p work          # fresh scratch space, no stale files from a failed run

notify() {   # best-effort push; never let a notification failure mask the real status
    [ -n "${NTFY_WEBHOOK_URL:-}" ] || return 0
    curl -fsS -X POST "$NTFY_WEBHOOK_URL" -d "$1" >/dev/null 2>&1 || true
}

# `set -e` aborts before any trailing `if [ $? -ne 0 ]` could run, so failure
# reporting has to hang off a trap instead.
CURRENT_STEP="startup"
on_failure() {
    local code=$?
    echo "=== FAILURE in ${CURRENT_STEP} (exit ${code}): $(date) ===" >> "$LOG"
    notify "Content pipeline FAILED at ${CURRENT_STEP} on $(hostname) — see $LOG"
    exit "$code"
}
trap on_failure ERR

# nice/ionice are best-effort: ionice is Linux-only, and neither exists in Git Bash.
NICE=""
command -v nice >/dev/null 2>&1 && NICE="nice -n 19"
command -v ionice >/dev/null 2>&1 && NICE="$NICE ionice -c3"

run_step() {
    CURRENT_STEP="$1"
    echo "--- $(date '+%T') START: $1 ---" >> "$LOG"
    # shellcheck disable=SC2086
    $NICE "$PYTHON" "scripts/$1" >> "$LOG" 2>&1
    echo "--- $(date '+%T') DONE: $1 ---" >> "$LOG"
}

run_ffmpeg() {
    CURRENT_STEP="$1"
    shift
    ffmpeg "$@" >> "$LOG" 2>&1
}

echo "=== Pipeline run: $(date) ===" >> "$LOG"

run_step generate_idea.py
run_step generate_script.py
run_step synthesize_audio.py
run_ffmpeg concat-audio -y -f concat -safe 0 -i work/audio_concat.txt -c copy work/voiceover.mp3
run_step fetch_images.py
run_step build_grid.py
run_step build_zoom_clips.py
run_ffmpeg concat-video -y -f concat -safe 0 -i work/video_concat.txt -c copy work/video_timeline.mp4
run_step build_captions.py
run_step render_final.py

if [ "${SKIP_UPLOAD:-0}" = "1" ]; then
    # Explicit opt-out for test runs, loudly logged — not a silent fallback.
    echo "=== SKIP_UPLOAD=1: not uploading, not recording the topic as used ===" >> "$LOG"
    notify "Content pipeline rendered work/final_video.mp4 (upload skipped)"
else
    run_step upload_youtube.py
    run_step update_state.py           # only after a successful publish
    notify "Content pipeline succeeded: $(sed -n 's/.*\"id\": \"\([^\"]*\)\".*/\1/p' work/upload_result.json | head -1)"
fi

echo "=== SUCCESS: $(date) ===" >> "$LOG"
