"""Production entry point. Keep one advisory lock across exec, including state."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import UTC, datetime

LOCK = Path("state/production.lock")
JOBS = Path("jobs")
# One hub stage each, in the order of stages.sh. A stage continues the night's job up to its name.
HUB_STAGES = ("setup", "idea", "script", "critique", "audio", "visuals", "thumbnail", "clips",
              "captions", "render", "export", "upload", "record")


def checked_job(name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", name):
        raise ValueError("Invalid job name")
    path = JOBS / name
    if JOBS.is_symlink() or path.is_symlink() or not path.is_dir():
        raise ValueError("Expected an existing local job directory")
    return path


def require_job() -> Path:
    fd = int(os.environ.get("PIPELINE_LOCK_FD", "-1"))
    if fd < 3 or not os.path.samestat(os.fstat(fd), LOCK.stat()):
        raise RuntimeError("Use run_pipeline.sh to hold the production lock")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return checked_job(os.environ["PIPELINE_JOB"])


def acquire() -> int:
    LOCK.parent.mkdir(exist_ok=True)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise
    return fd


def recover_private_job(job: Path) -> bool:
    """Under the production lock, return whether to resume in place."""
    from prepared_inputs import _read_regular

    ledger = Path("state/uploads.json")
    if ledger.exists() or ledger.is_symlink():
        entries = json.loads(_read_regular(ledger))
        if not isinstance(entries, dict) or job.name in entries:
            raise ValueError("Private recovery blocked by upload ledger; inspect before retry")
    if not (job.exists() or job.is_symlink()):
        return False
    checked_job(job.name)
    for name in ("studio", "upload_result.json"):
        path = job / name
        if path.exists() or path.is_symlink():
            raise ValueError(f"Private recovery cannot modify a job with {name}")
    completed = False
    for name in ("script.json", "idea.json"):
        path = job / name
        if path.exists() or path.is_symlink():
            # Refuse damaged or nonregular outputs without charging for them again.
            if not isinstance(json.loads(_read_regular(path)), dict):
                raise ValueError(f"Invalid saved private recovery output: {name}")
            completed = True
    if completed:
        return True

    abandoned = Path("state/abandoned")
    abandoned.mkdir(mode=0o700, exist_ok=True)
    if abandoned.is_symlink():
        raise ValueError("Unsafe abandoned jobs directory")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = abandoned / f"{job.name}-interrupted-{stamp}"
    if target.exists() or target.is_symlink():
        raise ValueError("Private recovery archive already exists")
    job.rename(target)
    print(f"Archived interrupted job at {target}", flush=True)
    return False


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--resume", help="finish an exported job without regenerating")
    group.add_argument("--continue-visual", help="render a prepared job after its licensed visual plan is supplied")
    group.add_argument("--prepare-only", action="store_true", help="stop after narration and await reviewed visuals")
    group.add_argument("--fresh-job", help="start one explicitly named new job (private trial)")
    group.add_argument("--until", choices=HUB_STAGES,
                       help="hub only: continue the job of HUB_RUN and stop after this stage")
    parser.add_argument("--recover-private-job", action="store_true",
                        help="allow safe recovery of the named private export-only job")
    args = parser.parse_args()
    if args.recover_private_job and (
        args.fresh_job is None or os.getenv("SKIP_UPLOAD") != "1"
        or os.getenv("PRIVACY_STATUS") != "private"
    ):
        parser.error("Private recovery requires --fresh-job, SKIP_UPLOAD=1 and private visibility")
    recovering = False
    try:
        fd = acquire()
    except BlockingIOError:
        sys.exit("Production busy. No job started.")
    if os.getenv("SKIP_UPLOAD", "0") not in ("0", "1"):
        sys.exit("Invalid SKIP_UPLOAD")
    if not args.prepare_only and os.getenv("SKIP_UPLOAD") != "1" and os.getenv("PRIVACY_STATUS") != "private":
        sys.exit("Upload requires explicit PRIVACY_STATUS=private")
    if args.resume is not None or args.continue_visual is not None:
        job = checked_job(args.resume if args.resume is not None else args.continue_visual)
        if args.resume is not None and not (job / "studio").is_dir():
            sys.exit("Resume requires a completed Studio export")
        if args.continue_visual is not None:
            if (job / "studio").exists() or (job / "upload_result.json").exists():
                sys.exit("Visual continuation cannot change an exported job")
            for name in ("timeline.json", "voiceover.mp3", "script.json"):
                if not (job / name).is_file():
                    sys.exit(f"Visual continuation requires {name}")
    elif args.fresh_job is not None:
        if not re.fullmatch(r"private-[0-9a-f]{32}", args.fresh_job):
            sys.exit("Invalid fresh private job name")
        JOBS.mkdir(exist_ok=True)
        if JOBS.is_symlink():
            sys.exit("Invalid jobs directory")
        job = JOBS / args.fresh_job
        if args.recover_private_job:
            recovering = recover_private_job(job)
        if not recovering:
            job.mkdir(mode=0o700)  # exclusive: a retry never overwrites a prior attempt
    elif args.until is not None:
        JOBS.mkdir(exist_ok=True)
        name = "hub-" + os.environ["HUB_RUN"]
        if re.fullmatch(r"hub-[a-zA-Z0-9_-]{1,70}", name) and not os.path.lexists(JOBS / name):
            (JOBS / name).mkdir(mode=0o700)
            print(f"JOB_CREATED: {name}", flush=True)
        job, recovering = checked_job(name), True
    else:
        JOBS.mkdir(exist_ok=True)
        if JOBS.is_symlink():
            sys.exit("Invalid jobs directory")
        job = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=JOBS))
    os.set_inheritable(fd, True)
    os.environ.update(PIPELINE_LOCK_FD=str(fd), PIPELINE_JOB=job.name,
                      PYTHON=sys.executable, RESUME="1" if args.resume is not None else "0",
                      RESUME_VISUAL="1" if args.continue_visual is not None else "0",
                      PRIVATE_RECOVERY="1" if recovering else "0",
                      PRIVATE_CHECKPOINTS="1" if args.recover_private_job or args.until else "0",
                      UNTIL=args.until or "",
                      PREPARE_ONLY="1" if args.prepare_only else "0")
    if args.resume is None and args.continue_visual is None and args.until is None:
        print(f"JOB_CREATED: {job.name}", flush=True)
    os.execv("/bin/bash", ["bash", "scripts/stages.sh"])


if __name__ == "__main__":
    main()
