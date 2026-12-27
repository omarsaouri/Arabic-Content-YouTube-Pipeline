# Independent signed review before an upload

> [!NOTE]
> Since 25 December 2026, private uploads need only the measured checks in `export_checks.py`.
> This signed review applies to any other visibility. Text below that says otherwise is older.

This gate applies to every **new** `videos.insert`, including `--resume`. `SKIP_UPLOAD=1`
still exports `jobs/<id>/studio` without requesting review. The upload command first
verifies the Studio manifest and files, checks the upload ledger for confirmed or
pending work, then requires review before connecting to YouTube or writing a new
pending intent. A confirmed private receipt can be reconstructed without review
or another insert. A pending or ambiguous insert remains blocked for manual
reconciliation; never delete its ledger row to retry.

## Reviewer procedure

1. Chief assigns an independent Quality Reviewer who did not produce the video,
   script, visuals, thumbnail, or claims. Chief provisions that reviewer's public
   RSA key at `reviewers/quality_reviewer.pub.pem` on the tested production checkout.
   The corresponding private key stays exclusively with the reviewer, outside the
   repo and job. This repository contains no trusted key, so uploads currently hold.
   Do not generate a production key in the pipeline or use the disposable test key.
2. Reviewer opens the **exact** `jobs/<id>/studio/video.mp4`, `thumbnail.png`,
   `title.txt`, `description.txt`, and `manifest.json`; watches and listens to the
   entire export. Check `studio.verify()` against source files, then calculate the
   SHA-256 of `manifest.json`. Inspect source records and licenses rather than
   trusting model output. If the bundle or source changes, start review again.
3. Produce `jobs/<id>/review/<check>.json` for **every** check named below. Each
   report must contain `check`, `status`, `observations`, and `manifest_sha256`.
   `status` is `pass` only when the check really ran and passed. A failed,
   unsupported, or unavailable check holds the export. Record the actual command,
   measured values, source links, frame times, and reviewer findings in
   `observations`; a brief claim without evidence is insufficient for approval.
   `visual_moments.json` must also contain `segments` with keys `sub0`–`sub7`,
   each listing at least 10 unique, nonempty moment IDs. Describe each ID's
   content and timestamp in observations. Different IDs alone do not prove
   different visuals; the reviewer must check the actual frames.
4. Create `review/evidence.json` with exactly `schema: 1`,
   `reviewer: "quality-reviewer"`, `job: <id>`, `manifest_sha256`, and `checks`.
   Each check entry has `status: "pass"`, a nonempty `method`, and `sha256` of its
   named report file. Serialize with `review_gate.canonical(payload)` and sign
   those bytes with the reviewer's private RSA key using SHA-256. Store the
   detached bytes at `review/signature.bin`. The gate verifies the signature
   against the Chief provisioned public key and all report hashes. The reviewer
   must never sign reports made by the producer or sign an uninspected export.
5. Run `SKIP_UPLOAD=0 PRIVACY_STATUS=private ./run_pipeline.sh --resume <id>` only after the
   evidence and key are in place. `export_checks.py` then probes and fully decodes
   the exact Studio video, checks stream count, size, duration, frame count,
   measured volume, title/language, caption word starts, and samples ten frames
   per story segment for substantial visual changes. A missing binary, file,
   measurement, or failed threshold stops before a service connection.
   Inspect the private YouTube receipt and actual
   uploaded video independently. Never change a prior upload as part of recovery.

## Required checks

| Check ID | Required evidence before `pass` |
| --- | --- |
| `arabic` | Full spoken MSA and original caption text read by an independent Arabic reviewer; names and numbers pronounced correctly. |
| `sources_facts` | Main claims checked against at least two reliable source links; legends labelled; no material error. |
| `thumbnail_honesty` | Exact thumbnail and title represent scenes and claims actually delivered in the export; phone-size readability. |
| `visual_rights_safety` | License and credit for each archive asset; generated scenes distinguished from historical photos; no prophets or Companions, hateful, graphic, or copied imagery. |
| `disclosure` | Determine whether synthetic/altered disclosure is required and verify insert body uses `containsSyntheticMedia`; description is accurate. |
| `similarity` | Compare story, opening, visuals, and pacing with recent videos and local topic/upload ledgers; no near duplicate. |
| `audio_video` | `ffprobe` confirms decodable video and audio streams, 1920×1080 output, expected codecs, no missing audio. |
| `captions_sync` | Compare original script, `timeline.json`, `captions.ass`, and sampled burned-in frames with spoken audio at start, middle, end of each segment; record offsets. |
| `duration` | `ffprobe` duration agrees with timeline/voiceover and planned 7–10 minute long-video range. |
| `volume` | `ffmpeg` loudness/peak measurement on final export, listened at normal level; no clipping or silent stretches. |
| `frames` | Decode the whole export with `ffmpeg -f null -`, inspect errors and freeze/repetition detection; explain intentional static intro/outro. |
| `language` | Spoken and written language is Arabic; YouTube body sets `defaultAudioLanguage=ar`. |
| `title` | Exact Studio title is Arabic, truthful, within YouTube limits, and matches description. |
| `visual_moments` | For **each** story segment `sub0`–`sub7`, sample at about five-second intervals and enumerate at least 10 distinct visual moments aligned to narration. Different encodings or tiny zoom movement of one image do not count as distinct moments. |

## Current hold and limits

This branch adds the mandatory signed evidence gate, deterministic media checks,
and offline regression tests. It does **not** generate or certify independent
review reports automatically. The reviewer must run the checks on real media,
record real results and sign only after all pass. The media checker verifies
caption timestamps against `timeline.json`, but it cannot prove pronunciation
or that the burned-in glyphs visually match the words. It samples frames for
substantial changes, but a reviewer still judges whether those are meaningful
distinct story moments. OMA-14's licensed per-job visual plan can render ten
word-timed shots per segment; no actual plan, real media self-check, reviewer
key or signed review evidence is present. Thus this branch remains incapable
of a new private insert until those inputs and checks are completed. Fixture reports and keys in
unit tests prove control flow only; they are not production approval. The local
ledger does not detect uploads made manually or by another checkout.

Rollback before production: revert the OMA-13 commit on the review branch.
After deployment, retain jobs and upload ledger during rollback, especially
pending or confirmed rows. Do not restore automatic inserts without an
equivalent independently reviewed gate.
