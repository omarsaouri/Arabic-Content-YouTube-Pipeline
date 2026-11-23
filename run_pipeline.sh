#!/usr/bin/env bash
# Daily unattended run. Every stage writes into work/, which is wiped first.
# -E matters: without it the ERR trap below is not inherited by run_step/run_ffmpeg,
# so a failing stage would exit silently with no log line and no notification.
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# LOG has to exist before the disablesleep call below can log to it.
DATE_TAG="$(date +%F)"
LOG="logs/${DATE_TAG}.log"
mkdir -p logs state
rm -rf work && mkdir -p work          # fresh scratch space, no stale files from a failed run

# Hold the machine awake for the whole run. launchd wakes it for StartCalendarInterval,
# but nothing then stops normal idle sleep from re-suspending the script mid-run — on
# 2026-08-14 that turned a ~20min run into 8+ hours of sleep/wake churn and left the
# claude CLI calls hitting a not-yet-settled network/keychain state after wake, aborting
# the run. -w $$ ties the assertion to this process, so it releases itself on exit.
# -i/-d/-m/-s cover idle/display/disk/system sleep, but on a laptop with the lid closed
# none of that matters: macOS forces clamshell sleep on lid-close regardless of any
# caffeinate assertion unless an external display is attached. That's confirmed to be
# what was happening every night from 2026-10-19 on — multi-hour gaps between log lines
# that should be seconds apart. `pmset disablesleep` is the one documented override;
# it needs root, hence the scoped NOPASSWD sudoers rule for exactly this command
# (/etc/sudoers.d/arabic-content-pipeline). `-n` fails loud instead of hanging on a
# password prompt that will never come if that rule is ever missing.
command -v caffeinate >/dev/null 2>&1 && caffeinate -i -d -m -s -w $$ &
sudo -n pmset -a disablesleep 1 >>"$LOG" 2>&1 \
    || echo "WARN: could not disable lid-close sleep (sudoers rule missing?) — run may stall if the lid is closed" >> "$LOG"

restore_sleep() {   # always undo disablesleep — independent of whether we also force-sleep below
    sudo -n pmset -a disablesleep 0 >>"$LOG" 2>&1 || true
}

# --- Explicit environment (cron/launchd don't source your shell rc files) ---
export PATH="$HOME/.nvm/versions/node/v20.19.3/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export PYTHONIOENCODING=utf-8          # Arabic in logs on a cp1252 console
[ -f .env ] && { set -a; . ./.env; set +a; }   # NTFY_WEBHOOK_URL, PRIVACY_STATUS, ...

# Prefer the project venv; the pinned deps live there, not in the system python.
PYTHON="$PROJECT_DIR/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$PROJECT_DIR/.venv/Scripts/python.exe"   # Windows layout
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || command -v python)"

notify() {   # best-effort push; never let a notification failure mask the real status
    [ -n "${NTFY_WEBHOOK_URL:-}" ] || return 0
    curl -fsS -X POST "$NTFY_WEBHOOK_URL" -d "$1" >/dev/null 2>&1 || true
}

# `set -e` aborts before any trailing `if [ $? -ne 0 ]` could run, so failure
# reporting has to hang off a trap instead.
CURRENT_STEP="startup"

# Only re-sleep when launchd woke the Mac unattended (no controlling tty) —
# a manual terminal run shouldn't put the dev's machine to sleep out from under them.
resleep() {
    [ -t 1 ] && return 0
    sleep 5   # let notify()'s curl call and the log write land before sleeping
    command -v pmset >/dev/null 2>&1 && pmset sleepnow || true
}

on_failure() {
    local code=$?
    echo "=== FAILURE in ${CURRENT_STEP} (exit ${code}): $(date) ===" >> "$LOG"
    notify "Content pipeline FAILED at ${CURRENT_STEP} on $(hostname) — see $LOG"
    restore_sleep
    resleep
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

# Advisory-only step: its output enriches a later stage but is never required. It must
# not abort the run even if the script crashes unexpectedly. fetch_trending.py is already
# designed to exit 0 on any expected degradation (see its carve-out comment); this
# wrapper is the orchestration-level belt-and-suspenders so an *unexpected* crash
# (e.g. an import error) still can't take the pipeline down. Deliberately NOT under the
# ERR trap: the `|| ...` makes the failure non-fatal and logs it loudly.
run_step_optional() {
    CURRENT_STEP="$1"
    echo "--- $(date '+%T') START (optional): $1 ---" >> "$LOG"
    # shellcheck disable=SC2086
    if $NICE "$PYTHON" "scripts/$1" >> "$LOG" 2>&1; then
        echo "--- $(date '+%T') DONE: $1 ---" >> "$LOG"
    else
        echo "--- $(date '+%T') WARN: optional step $1 failed (exit $?), continuing ---" >> "$LOG"
        notify "Content pipeline: optional step $1 failed but run continues"
    fi
}

run_ffmpeg() {
    CURRENT_STEP="$1"
    shift
    ffmpeg "$@" >> "$LOG" 2>&1
}

echo "=== Pipeline run: $(date) ===" >> "$LOG"

# Bounded wait for network after a Power Nap wake — Wi-Fi/DNS can take a few seconds
# to settle, and that showed up as the claude CLI returning empty output on the first
# call of the day. Doesn't fail the run itself either way; it just gives the network
# a head start before the (already-retried) claude calls begin.
CURRENT_STEP="network-wait"
for i in $(seq 1 10); do
    curl -fsS --max-time 3 https://api.anthropic.com >/dev/null 2>&1 && break
    sleep 3
done

run_step_optional fetch_trending.py   # advisory trending signal for idea seeding; never fatal
run_step generate_idea.py
run_step generate_script.py
run_step critique_script.py            # hard quality gate: ScriptQualityError aborts the run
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
restore_sleep
resleep
