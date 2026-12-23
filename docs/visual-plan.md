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

The initial run creates the job and reaches `build_visual_plan.py`; if the plan
and reviewed package are absent it stops before rendering. The old
`fetch_images.py` step is bypassed because it did not record exact source
licenses for the grid. After sourcing images and the plan or package, run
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

## Script-bound reviewed story packages (OMA-15)

Fresh jobs now run `build_visual_plan.py` immediately before `build_grid.py`.
Place a reviewed package at `story_packages/<sha256-of-exact-script.json>/package.json`,
with its local assets under that directory's `visual_assets/`. The directory
name and both `script_sha256` fields must equal `sha256sum jobs/<id>/script.json`.
Since a newly generated script is not known in advance, a fresh run without a
matching reviewed package stops at this stage. Prepare the package after the
script exists, then run `SKIP_UPLOAD=1 ./run_pipeline.sh --continue-visual <id>`
on the held job. The locked continuation builds the plan from the matching
package, or validates an existing explicit manual plan. Exported jobs remain
immutable.

The package is schema 1 with `script_sha256`, `review`, and `segments`. `review`
contains `script_sha256`, nonempty `reviewer` and `reviewed_at`, and literal
`rights_checked: true` and `safety_checked: true`. These are declarations from
the actual reviewer, not fields that this code sets or independently verifies.
The reviewer must verify every asset's license, factual claim, crop, visual
safety, and absence of prohibited depictions. Only approved local assets may
be copied into this package; no automatic retrieval or generation is performed.

`segments` has exactly `sub0` through `sub7`, each with ten reviewed shots in
order. Each shot has the OMA-14 fields above, except it uses `anchor` instead
of `word_index`. `anchor` is a short exact phrase from the actual segment word
stream, for example `"في هذه المدينة"`. It must match contiguous timed words
uniquely within that shot's timing window; shot zero must match word zero.
Repeated or late phrases hold the run. The code writes computed `word_index`
values, the exact script and package hashes, and review metadata to the plan.
The existing plan validator then checks all 80 shots, source fields, licenses,
asset hashes, image dimensions, crops and timing before rendering. The plan
is installed atomically; an existing plan is validated and never overwritten.
Generated plans retain the script and package hashes: a changed script or a
changed package still present on retry holds the run. A complete locked plan
can continue if the source package is later moved, since its reviewed assets
and attribution were copied and are revalidated inside the job.
An interrupted install may leave the copied `visual_assets` directory; retry
only succeeds if it matches the same reviewed package byte for byte.

Example package outline (illustrative values, never usable as real review):

```json
{
  "schema": 1,
  "script_sha256": "<hash of exact script.json bytes>",
  "review": {
    "script_sha256": "<same hash>",
    "reviewer": "<reviewer identity>",
    "reviewed_at": "<UTC timestamp>",
    "rights_checked": true,
    "safety_checked": true
  },
  "segments": {
    "sub0": [{"id": "unique-id", "anchor": "<actual spoken words>",
              "kind": "image", "asset": "visual_assets/example.jpg",
              "sha256": "<exact asset hash>", "source": {"url": "<HTTPS source>",
              "title": "<title>", "creator": "<creator>", "credit": "<credit>",
              "license": "CC-BY-4.0", "license_url": "<HTTPS license>",
              "claim": "<verified claim>"}}],
    "sub1": [], "sub2": [], "sub3": [], "sub4": [], "sub5": [],
    "sub6": [], "sub7": []
  }
}
```

The outline omits the remaining shots; the validator requires ten per segment,
at least one image per segment, and all OMA-14 attribution fields. Local
`story_packages/` is ignored by git to keep reviewed media out of code commits.
Rollback is a revert of the OMA-15 code commit before deployment; retain any
already-created job plans and Studio exports unchanged.
This branch has no available ffmpeg/ffprobe or pinned Python environment, so
the real media self-check and full private result remain pending.

Rollback before deployment: revert the OMA-14 commit on the development
branch. After any deployment, retain every job, Studio export, review file,
and upload ledger entry; an exported manifest must never be rewritten or
resumed through a different renderer version.

## Automatic licensed plan for a fresh job (OMA-18 candidate)

When an exact-script reviewed package is absent, `build_visual_plan.py` asks
Wikimedia Commons for four bitmap files per segment using the script's English
visual prompt. Fresh `generate_script.py` output must include each subtopic's
`visual_evidence` with `subject_en` (specific event or object), `place_en`
(named place), and `event_year` (1000–2099 integer or null). The prompt must
contain the exact phrase `<subject_en> in <place_en>` and the same year when
given. Ambiguous prompts hold before network access. Older scripts without
this record remain usable only with explicit/manual reviewed packages.
It accepts only files whose Commons metadata records a supported
CC license and canonical license URL, artist, credit, description, HTTPS file
page and image URL. Both the title and description must independently name
the subject and place, and the event year when given. Other historical or
current years and conflicting named locations reject a candidate. Place names
must match completely after a location preposition: Lisbon Falls does not
match Lisbon, while New York matches as two words. Years followed by an
underscore suffix still count as dates. It rejects
named sensitive or synthetic subjects and files too small
or visually uniform for distinct details. Every segment uses four source
images and six nonoverlapping left/right detail views, timed to ten actual
spoken words. The plan binds hashes of the script, timeline and exact asset
bytes; all 80 moments pass the existing validator before an atomic install.
An insufficient match, rights record, or suitable asset stops the job before
rendering and upload. Existing explicit plans and matching reviewed packages
remain authoritative. Attribution and required credits flow into the Studio
export and description. Commons metadata is not an independent rights/facts or
visual-safety review. The separate signed review remains required for ordinary
uploads; a private trial can use only the exact-job deterministic check path.
