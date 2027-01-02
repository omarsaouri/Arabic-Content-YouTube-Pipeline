# Internal entry only. The lock descriptor survives the shell and its stages.
set -Eeuo pipefail
"$PYTHON" -c 'import jobs; jobs.require_job()'
WORK="jobs/$PIPELINE_JOB"
LOG="logs/$(date +%F).log"
# `set -e` aborts before any trailing `if [ $? -ne 0 ]` could run, so failure
# reporting has to hang off a trap instead.
CURRENT_STEP="startup"
sleep_changed=0
sleep_change_pending=0
caffeinate_pid=""

warn_power() {
    printf 'WARN: %s\n' "$1" >> "$LOG"
    printf 'WARN: %s\n' "$1" >&2
}

# Phone alert for real runs only. The address goes through stdin, not the process list,
# and a failed alert never changes the result of the run.
notify() {
    [ -n "${NTFY_WEBHOOK_URL:-}" ] && [ "${SKIP_UPLOAD:-0}" != 1 ] && [ "${PREPARE_ONLY:-0}" != 1 ] || return 0
    printf 'url = "%s"\n' "$NTFY_WEBHOOK_URL" |
        curl -fsS --max-time 15 --retry 2 -K - -H "Title: $1" -d "$2" >/dev/null 2>&1 ||
        warn_power 'phone alert could not be sent'
}

# EXIT is the sole cleanup path. Keep the original failure/signal status, but
# make a successful run fail if its own power change cannot be restored.
on_exit() {
    local status=$?
    trap - EXIT ERR
    trap '' HUP INT TERM  # a second signal cannot interrupt restoration
    # A signal can land after pmset changes the value but before its command
    # returns. With an off baseline, restore only if a fresh read sees on.
    if [ "$sleep_change_pending" = 1 ] && [ "$sleep_changed" = 0 ]; then
        if [[ "$(pmset -g 2>/dev/null || true)" =~ SleepDisabled[[:space:]]+1 ]]; then
            sleep_changed=1
        fi
    fi
    if [ "$sleep_changed" = 1 ]; then
        if ! sudo -n pmset -a disablesleep 0 >>"$LOG" 2>&1; then
            warn_power 'could not restore SleepDisabled to its prior off state; inspect pmset -g on the Mac'
            if [ "$status" -eq 0 ]; then status=1; fi
        fi
    fi
    if [ -n "$caffeinate_pid" ]; then
        kill "$caffeinate_pid" 2>/dev/null || true
        wait "$caffeinate_pid" 2>/dev/null || true
    fi
    if [ -n "${UNTIL:-}" ] && { [ "$status" -ne 0 ] || [ "$UNTIL" != record ]; }; then
        : # the hub retries, waits and alerts by itself; only the finished night is announced here
    elif [ "$status" -eq 0 ]; then
        notify "Video ready to watch" "Private: https://youtu.be/$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$WORK/upload_result.json" 2>/dev/null || true)"
    else
        notify "Video run failed" "Stopped at ${CURRENT_STEP} (exit ${status}). Nothing was made public."
    fi
    exit "$status"
}
trap on_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# The production lock has already been verified above. A Mac with a readable
# prior off state may use its existing scoped sudoers rule for this run only.
# Unknown state or denial stays on caffeinate alone; keep the lid open.
if command -v caffeinate >/dev/null 2>&1; then
    caffeinate -i -d -m -s -w $$ &
    caffeinate_pid=$!
fi
sleep_state=""
if command -v pmset >/dev/null 2>&1; then
    if power_status="$(pmset -g 2>/dev/null)"; then
        while IFS= read -r line; do
            if [[ "$line" =~ ^[[:space:]]*SleepDisabled[[:space:]]+([01])[[:space:]]*$ ]]; then
                if [ -n "$sleep_state" ]; then sleep_state=unknown; break; fi
                sleep_state="${BASH_REMATCH[1]}"
            fi
        done <<< "$power_status"
    fi
fi
case "$sleep_state" in
    0) if [ -n "${UNTIL:-}" ]; then
        # $PPID is the hub's worker: every launcher before this one used exec.
        "$PYTHON" scripts/core/sleep_guard.py "$PPID" >>"$LOG" 2>&1 ||
            warn_power 'closed-lid protection denied; continue with caffeinate and lid open'
       else
        sleep_change_pending=1
        if command -v sudo >/dev/null 2>&1 && sudo -n pmset -a disablesleep 1 >>"$LOG" 2>&1; then
            sleep_changed=1
        else
            warn_power 'closed-lid protection denied; continue with caffeinate and lid open'
        fi
        sleep_change_pending=0
       fi ;;
    1) printf 'INFO: SleepDisabled was already on; leaving it unchanged\n' >> "$LOG" ;;
    *) warn_power 'SleepDisabled baseline unknown; continue with caffeinate and lid open' ;;
esac

on_failure() {
    local code=$?
    echo "=== FAILURE in ${CURRENT_STEP} (exit ${code}): $(date) ===" >> "$LOG"
    exit "$code"
}
trap on_failure ERR

# nice/ionice are best-effort: ionice is Linux-only, and neither exists in Git Bash.
NICE=""
command -v nice >/dev/null 2>&1 && NICE="nice -n 19"
command -v ionice >/dev/null 2>&1 && NICE="$NICE ionice -c3"

progress() {
    local line
    line="--- $(date '+%T') $* ---"
    printf '%s\n' "$line" >> "$LOG"
    if { true >&9; } 2>/dev/null; then
        printf '%s\n' "$line" >&9
    else
        printf '%s\n' "$line" >&2
    fi
}

# A step is named by its file; the glob finds the folder that holds it.
run_step() {
    CURRENT_STEP="$1"
    progress "START: $1"
    case "$1" in
        generate_idea.py|generate_script.py|critique_script.py)
            progress "$1: this step can take several minutes, do not press Ctrl-C" ;;
    esac
    if [ "$1" = generate_script.py ] && { true >&9; } 2>/dev/null; then
        # Mirror script diagnostics to the launcher while retaining the stage exit status.
        # shellcheck disable=SC2086
        $NICE "$PYTHON" scripts/*/"$1" 2>&1 >> "$LOG" | tee -a "$LOG" >&9
    else
        # shellcheck disable=SC2086
        $NICE "$PYTHON" scripts/*/"$1" >> "$LOG" 2>&1
    fi
    progress "DONE: $1"
}

# Advisory-only step: its output enriches a later stage but is never required. It must
# not abort the run even if the script crashes unexpectedly. fetch_trending.py is already
# designed to exit 0 on any expected degradation (see its carve-out comment); this
# wrapper is the orchestration-level belt-and-suspenders so an *unexpected* crash
# (e.g. an import error) still can't take the pipeline down. Deliberately NOT under the
# ERR trap: the `|| ...` makes the failure non-fatal and logs it loudly.
run_step_optional() {
    CURRENT_STEP="$1"
    progress "START: $1 (optional)"
    local code=0
    # shellcheck disable=SC2086
    $NICE "$PYTHON" scripts/*/"$1" >> "$LOG" 2>&1 || code=$?
    if [ "$code" = 0 ]; then
        progress "DONE: $1"
    elif [ "$code" = 75 ]; then
        exit 75  # the hub asked this stage to wait; it runs again later
    else
        progress "DONE: $1 (optional step failed with exit $code, continuing)"
    fi
}

# Hub only: each hub stage runs this whole file, skips what is saved and ends here.
stop_after() {
    if [ "${UNTIL:-}" = "$1" ]; then
        exit 0
    fi
}

run_ffmpeg() {
    CURRENT_STEP="$1"
    shift
    progress "START: $CURRENT_STEP"
    ffmpeg "$@" >> "$LOG" 2>&1
    progress "DONE: $CURRENT_STEP"
}

checkpoint() {
    local marker="$WORK/.done-${2}"
    if [ "$PRIVATE_RECOVERY" = 1 ] && [ -f "$marker" ]; then
        return
    fi
    "$@"
    if [ "$PRIVATE_CHECKPOINTS" = 1 ]; then
        : > "$marker"
    fi
}

run_prepared() {
    CURRENT_STEP="prepared-inputs:$1"
    progress "START: $CURRENT_STEP"
    "$PYTHON" scripts/core/prepared_inputs.py "$1" >> "$LOG" 2>&1
    progress "DONE: $CURRENT_STEP"
}

has_saved_output() {
    [ "$PRIVATE_RECOVERY" = 1 ] && { [ -e "$WORK/$1" ] || [ -L "$WORK/$1" ]; }
}

echo "=== Job $PIPELINE_JOB: $(date) ===" >> "$LOG"

if [ "$RESUME" = 0 ] && [ "$RESUME_VISUAL" = 0 ] && ! has_saved_output prepared_inputs.json; then
    # Bounded wait for network after a Power Nap wake — Wi-Fi/DNS can take a few seconds
    # to settle, and that showed up as the claude CLI returning empty output on the first
    # call of the day. Doesn't fail the run itself either way; it just gives the network
    # a head start before the (already-retried) claude calls begin.
    CURRENT_STEP="network-wait"
    progress "START: network-wait"
    for i in $(seq 1 10); do
        curl -sS --max-time 3 https://api.anthropic.com >/dev/null 2>&1 && break
        sleep 3
    done
    progress "DONE: network-wait"

    if ! has_saved_output idea.json && ! has_saved_output script.json; then
        checkpoint run_step_optional fetch_trending.py
        stop_after setup
        run_step generate_idea.py
    fi
    stop_after setup
    stop_after idea
    if ! has_saved_output script.json; then
        run_step generate_script.py
    fi
    stop_after script
    if has_saved_output script_critique.json; then
        run_prepared validate-critique
    else
        run_step critique_script.py
    fi
    stop_after critique
    checkpoint run_step synthesize_audio.py
    checkpoint run_ffmpeg concat-audio -y -f concat -safe 0 -i "$WORK/audio_concat.txt" -c copy "$WORK/voiceover.mp3"
    run_prepared save
    if [ "$PREPARE_ONLY" = 1 ]; then
        echo "=== AWAITING VISUALS: job $PIPELINE_JOB prepared; no render, upload or state update ===" >> "$LOG"
        echo "AWAITING VISUALS: job $PIPELINE_JOB; supply reviewed assets, then use --continue-visual"
        exit 0
    fi
fi
case "${UNTIL:-}" in setup|idea|script|critique|audio) exit 0 ;; esac
if [ "$RESUME" = 0 ]; then
    run_prepared validate
    checkpoint run_step build_visual_plan.py
    stop_after visuals
    checkpoint run_step_optional thumbnail.py
    stop_after thumbnail
    checkpoint run_step build_grid.py
    checkpoint run_step build_zoom_clips.py
    checkpoint run_ffmpeg concat-video -y -f concat -safe 0 -i "$WORK/video_concat.txt" -c copy "$WORK/video_timeline.mp4"
    stop_after clips
    checkpoint run_step build_captions.py
    stop_after captions
    run_prepared validate
    checkpoint run_step render_final.py
    stop_after render
fi
run_step studio.py
stop_after export

if [ "${SKIP_UPLOAD:-0}" = "1" ]; then
    # Explicit opt-out for test runs, loudly logged — not a silent fallback.
    echo "=== SKIP_UPLOAD=1: not uploading, not recording the topic as used ===" >> "$LOG"
else
    run_step upload_youtube.py
    stop_after upload
    run_step update_state.py           # only after a successful publish
fi

echo "=== SUCCESS: $(date) ===" >> "$LOG"
