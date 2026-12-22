# Prepared narration handoff (OMA-16)

From this repo's tested development branch, an authorized private workflow may
run `./run_pipeline.sh --prepare-only`. The command generates the
idea, script, passing critique, timeline and concatenated voiceover, then exits
successfully with `AWAITING VISUALS: job <id>` on stdout. It does not render,
export, upload or mark a topic used. The job ID is the directory name under
`jobs/`. This is an incomplete video, not a completed Studio export.

The locked preparation writes `jobs/<id>/prepared_inputs.json` atomically. It
contains schema 1, the job ID, and SHA-256 hashes of the exact `idea.json`,
`script.json`, `script_critique.json`, `timeline.json`, and `voiceover.mp3` bytes.
The critique must explicitly say it passed and carry matching idea and script
hashes from the critique stage. Normal fresh jobs save the same
record before visual planning. Keep the job and its record together.

Supply the reviewed package or explicit licensed visual plan as described in
`docs/visual-plan.md`, using the exact script from this job. Then run
`SKIP_UPLOAD=1 ./run_pipeline.sh --continue-visual <id>`. The locked continuation
checks the record before building visuals and again immediately before final
render. A changed, missing, symlinked, non-regular (including a named pipe),
empty, or cross-job recorded input stops
the run. An exported job cannot use this path. Once a Studio export exists,
independent review and any authorized private insert use `--resume <id>` under
`docs/pre-upload-review.md`; that path does not regenerate media.

Do not edit the recorded files or copy a record between jobs. If preparation
was interrupted before the record was installed, launch a new job. If a recorded
file changes, start a new job and obtain fresh reviewed visuals. An incomplete
visual continuation may be retried on the same job only while its recorded
inputs still match and no Studio export exists. Preserve existing exports and
upload ledgers during rollback. Revert the OMA-16 commit on the development
branch before deployment if needed; do not delete production jobs or receipts.

These hashes detect local file changes. They do not verify factual quality,
license claims, external package approval, or a real video. The separate visual
validator, media checks, and independent review remain required. No live media
run or upload is implied by offline fixture tests.
