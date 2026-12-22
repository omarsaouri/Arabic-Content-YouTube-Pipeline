# Phase 1 offline review

The revised account and private-run gates are documented in
[`private-run-readiness.md`](private-run-readiness.md). Its 22 December 2026
mission policy supersedes the older subscription-only summary below.

This branch has no launch authority. Use only fixture tests until Chief of Staff authorizes a live trial. Production remains on tested master.

## Local checks

From the branch root, run these with the supported Python 3.11+ interpreter when available.

```sh
bash -n run_pipeline.sh && bash -n scripts/stages.sh
PYTHONPATH=scripts python3 -m unittest discover -s tests -v
for stage in generate_idea generate_script critique_script upload_youtube update_state
do
    python3 "scripts/$stage.py" --self-check || exit 1
done
```

Tests create private temporary fixtures in the checkout. They use a restricted PATH and doubles for power, network, models, media and YouTube. Fixture bytes cannot establish media quality. Do not put secrets or production history in the worktree.

## Operational changes for review

* The entry point takes a nonblocking macOS file lock in state/production.lock before creating a job. Shell and stages inherit its descriptor. Never unlink a held lock. Caffeinate expires with the shell. No global sleep settings change, so closed-lid operation still needs a supervised test.
* Each launch gets a fresh jobs/ID. A failed job remains for inspection. No automatic deletion or retention policy exists. Allow space for the extra Studio video copy. The real state/topics_used.json must be present and valid. Never replace missing production history with an empty list.
* Text uses subscription CLI defaults. Each call checks login, permits up to two primary attempts and one alternate, and skips repeat attempts on authentication or quota errors. The script writer's provider cannot judge that script. With two providers this leaves one independent company for the three critic roles. The multi-company blind benchmark belongs to a later phase. Error logs classify new failures without printing model process output. Old empty diagnostics cannot establish a cause. Verify CLI status schemas, search access, no paid overage and model quality separately before production.
* The critic sees prior topics and must explicitly reject paraphrases. Token matching separately rejects normalized repeats and substantial overlap. This heuristic can miss aliases or overreject related subjects. The reviewer still checks semantic similarity and facts.
* SKIP_UPLOAD=1 stops after a complete jobs/ID/studio export, without recording a used topic. It still runs generation and is **not an offline test**. The export includes video, thumbnail, Arabic title and description, and a private manifest. The pipeline requires explicit PRIVACY_STATUS=private for any insert. It conservatively sets the synthetic media disclosure. Review real files, licenses, disclosure and metadata before any authorized use. Manual Studio actions are outside the local ledger. Do not resume a manually uploaded bundle through the API.
* For an authorized recovery, run_pipeline.sh --resume ID verifies a completed export and skips all generation. An interrupted pre-export job requires a fresh launch. If state/uploads.json says confirmed, resuming that job repairs the local receipt and history without inserting or changing a thumbnail. Recorded jobs also skip insert. If pending, stop and reconcile with the authorized channel operator in Studio. Do not clear the entry or retry automatically. Pending and confirmed entries prevent other inserts. Preserve ledger, jobs and history together. Local protection cannot detect independent uploads outside this history.
* Upload gates here cover the foundation only. Existing render checks, topic and script gates and bundle consistency do not establish full audiovisual, rights, fact or reviewer acceptance. Real media, live accounts, power behavior and private upload remain unverified.

## Rollback

Before deployment, leave master and its local edit untouched. To undo this change on a clean review branch, revert only the OMA-3 commits in reverse order. Preserve the earlier rules and OAuth commits and all ignored state. Keep the scheduler off the review branch. Never run the older uploader against an unresolved insert or restore forced sleep to production.
