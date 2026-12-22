# Internal entry only. The lock descriptor survives the shell and its stages.
set -Eeuo pipefail
"$PYTHON" -c 'import sys; sys.path.insert(0, "scripts"); import jobs; jobs.require_job()'
WORK="jobs/$PIPELINE_JOB"
LOG="logs/$(date +%F).log"
# Tie the assertion to the shell. Never change machine-wide power settings.
if command -v caffeinate >/dev/null 2>&1; then
    caffeinate -i -d -m -s -w $$ &
fi

# `set -e` aborts before any trailing `if [ $? -ne 0 ]` could run, so failure
# reporting has to hang off a trap instead.
CURRENT_STEP="startup"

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
    fi
}

run_ffmpeg() {
    CURRENT_STEP="$1"
    shift
    ffmpeg "$@" >> "$LOG" 2>&1
}

echo "=== Job $PIPELINE_JOB: $(date) ===" >> "$LOG"

if [ "$RESUME" = 0 ] && [ "$RESUME_VISUAL" = 0 ]; then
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
    run_ffmpeg concat-audio -y -f concat -safe 0 -i "$WORK/audio_concat.txt" -c copy "$WORK/voiceover.mp3"
    CURRENT_STEP="prepared-inputs"
    "$PYTHON" scripts/prepared_inputs.py save >> "$LOG" 2>&1
    if [ "$PREPARE_ONLY" = 1 ]; then
        echo "=== AWAITING VISUALS: job $PIPELINE_JOB prepared; no render, upload or state update ===" >> "$LOG"
        echo "AWAITING VISUALS: job $PIPELINE_JOB; supply reviewed assets, then use --continue-visual"
        exit 0
    fi
fi
if [ "$RESUME" = 0 ]; then
    CURRENT_STEP="validate-prepared-inputs"
    "$PYTHON" scripts/prepared_inputs.py validate >> "$LOG" 2>&1
    run_step build_visual_plan.py
    run_step build_grid.py
    run_step build_zoom_clips.py
    run_ffmpeg concat-video -y -f concat -safe 0 -i "$WORK/video_concat.txt" -c copy "$WORK/video_timeline.mp4"
    run_step build_captions.py
    CURRENT_STEP="validate-prepared-inputs-before-render"
    "$PYTHON" scripts/prepared_inputs.py validate >> "$LOG" 2>&1
    run_step render_final.py
fi
run_step studio.py

if [ "${SKIP_UPLOAD:-0}" = "1" ]; then
    # Explicit opt-out for test runs, loudly logged — not a silent fallback.
    echo "=== SKIP_UPLOAD=1: not uploading, not recording the topic as used ===" >> "$LOG"
else
    run_step upload_youtube.py
    run_step update_state.py           # only after a successful publish
fi

echo "=== SUCCESS: $(date) ===" >> "$LOG"
