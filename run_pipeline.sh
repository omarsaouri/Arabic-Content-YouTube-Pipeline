#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# --- Explicit environment (cron doesn't source your shell rc files) ---
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export HOME="/home/$(whoami)"
set -a; source .env; set +a   # loads e.g. NTFY_WEBHOOK_URL — no LLM API key needed here

DATE_TAG="$(date +%F)"
LOG="logs/${DATE_TAG}.log"
mkdir -p logs state work

# Fresh scratch space each run
rm -rf work && mkdir -p work

run_step() {
    echo "--- $(date '+%T') START: $1 ---" >> "$LOG"
    nice -n 19 ionice -c3 python3 "scripts/$1" >> "$LOG" 2>&1
    echo "--- $(date '+%T') DONE: $1 ---" >> "$LOG"
}

{
    echo "=== Pipeline run: $(date) ==="
    run_step generate_idea.py
    run_step generate_script.py
    run_step synthesize_audio.py
    ffmpeg -y -f concat -safe 0 -i work/audio_concat.txt -c copy work/voiceover.mp3 >> "$LOG" 2>&1
    run_step fetch_images.py
    run_step build_grid.py
    run_step build_zoom_clips.py
    ffmpeg -y -f concat -safe 0 -i work/video_concat.txt -c copy work/video_timeline.mp4 >> "$LOG" 2>&1
    run_step build_captions.py
    run_step render_final.py
    run_step upload_youtube.py
    run_step update_state.py
    echo "=== SUCCESS: $(date) ==="
} >> "$LOG" 2>&1

if [ $? -ne 0 ]; then
    echo "=== FAILURE: $(date) ===" >> "$LOG"
    curl -s -X POST "${NTFY_WEBHOOK_URL:-}" \
         -d "Content pipeline failed on $(hostname) — see $LOG" || true
    exit 1
else
    curl -s -X POST "${NTFY_WEBHOOK_URL:-}" \
         -d "Content pipeline succeeded: $(cat work/upload_result.json | python3 -c 'import json,sys;print(json.load(sys.stdin).get("id",""))' 2>/dev/null)" || true
fi
