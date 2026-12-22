# OMA-14 visual plan input and hold

`jobs/<id>/visual_plan.json` is a UTF-8 JSON object with `schema: 1` and
`segments` containing exactly `sub0` through `sub7`. Each segment has exactly
10 shots in narration order. A shot has a globally unique `id`, zero-based
`word_index` into that segment's `timeline.json` words, `kind`, and `source`.
Each segment needs at least one licensed archive image, which also supplies its
intro/outro grid bubble and thumbnail. The first shot uses word 0; each later shot begins at the actual timestamp of
its chosen word and must fall within 4% of its ten-bin boundary. This keeps
the OMA-13 ten-frame sampler inside ten different shots. The first frame starts
at the segment boundary to cover leading silence. The renderer converts word
starts to 30 fps frame boundaries and preserves the segment's frame count.
The first and last shot blend to the full-grid zoom transition. The sub3
reminder, original captions, and intro/outro grid clips remain in place.

Kinds:

* `image`: `asset` and `sha256` for a real archive image in
  `jobs/<id>/visual_assets/`.
* `detail`: same, plus `crop: [x,y,width,height]` in source pixels. Distinct
  crops must use materially different coordinates, not tiny shifts.
* `text`: `text` is a short manually authored Arabic phrase drawn with Cairo
  and RAQM. Its claim must be backed by the `source` record. Generated images
  must contain no Arabic lettering.

Every `source` must contain nonempty `url`, `title`, `creator`, `credit`,
`license`, `license_url`, and `claim`; URLs use HTTPS. Accepted licenses are
CC0-1.0, CC-BY and CC-BY-SA versions 2.0, 2.5, 3.0 and 4.0, and Public Domain. The Visual Director must
check the exact asset's rights and factual claim before entering this data.
The validator checks paths, image decoding and dimensions, SHA-256, timing,
distinct IDs/content and source fields. It cannot establish that a source
actually grants the stated license or that a crop is meaningful; the
independent Quality Reviewer must inspect those and check for prohibited
depictions of prophets or Companions. Do not supply invented provenance.

Example of one entry inside `segments.sub0` (repeat with ten timed shots for
each segment):

```json
{
  "id": "sub0-archive-building",
  "word_index": 0,
  "kind": "image",
  "asset": "visual_assets/building.jpg",
  "sha256": "<64 lowercase hex characters of the exact file>",
  "source": {
    "url": "https://commons.wikimedia.org/wiki/File:Example.jpg",
    "title": "Example building photograph",
    "creator": "Named photographer",
    "credit": "Named photographer / Wikimedia Commons",
    "license": "CC-BY-SA-4.0",
    "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
    "claim": "The pictured building is the one named in this narrated sentence"
  }
}
```

This is a shape example only; its source and attribution are placeholders and
must never be used as real provenance.

The initial run creates the job and reaches `build_grid.py`; if the plan
is absent it stops before rendering. The old `fetch_images.py` step is bypassed
because it did not record exact source licenses for the grid. After sourcing
images and the plan, run
`SKIP_UPLOAD=1 ./run_pipeline.sh --continue-visual <id>` to finish that job
under the production lock. `--continue-visual` rejects exported jobs and
requires the earlier timeline, audio and script. It rebuilds the grid from
the plan before the story clips. A repeat continuation
overwrites generated clips and revalidates all input. An exported job is
immutable: review and upload use `--resume <id>` only. New work on the original
job requires a fresh job, not mutation of an export.

`visual_attribution.json` records every moment, word start, exact output frame start, source, license,
asset hash and plan hash. Studio copies the record, binds its SHA-256 and the
plan SHA-256 to `manifest.json`, and includes deduplicated source credits in
the video description. Oversized credits hold export. OMA-13 then checks the
exact manifest and real frames; signed reviewer evidence remains mandatory.

Media self-check on a tool-equipped checkout: install the pinned dependencies,
verify Pillow RAQM and `ffmpeg`/`ffprobe`; create a private 7–10 minute fixture
with 8 real 45–55 second segments, 50+ timed words each, 10 licensed shots per
segment, intro/outro, voice and captions; run `--continue-visual` with
`SKIP_UPLOAD=1`. Inspect the Studio export at the ten sample points for every
segment, compare shot boundaries with spoken word starts, check Arabic shaping,
reminder fade, intro/outro and captions, and run `export_checks.check_export`.
Then rerun continuation only before export or start a fresh fixture. Do not
sign a review or upload from synthetic fixture evidence.

Current integration gap: the Visual Director must populate a per-job plan
manually after narration timing is available. Archive retrieval, rights
verification, shot design, generation provenance for synthetic scenes, and an
automated plan producer are separate work. This private-test contract accepts
licensed archive images and sourced text cards only.
This branch has no available ffmpeg/ffprobe or pinned Python environment, so
the real media self-check and full private result remain pending.

Rollback before deployment: revert the OMA-14 commit on the development
branch. After any deployment, retain every job, Studio export, review file,
and upload ledger entry; an exported manifest must never be rewritten or
resumed through a different renderer version.
