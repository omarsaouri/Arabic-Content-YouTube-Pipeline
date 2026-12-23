"""Production entry point. Keep one advisory lock across exec, including state."""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime

LOCK = Path("state/production.lock")
JOBS = Path("jobs")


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


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--resume", help="finish an exported job without regenerating")
    group.add_argument("--continue-visual", help="render a prepared job after its licensed visual plan is supplied")
    group.add_argument("--prepare-only", action="store_true", help="stop after narration and await reviewed visuals")
    group.add_argument("--fresh-job", help="start one explicitly named new job (private trial)")
    args = parser.parse_args()
    try:
        fd = acquire()
    except BlockingIOError:
        sys.exit("Production busy. No job started.")
    if os.getenv("SKIP_UPLOAD", "0") not in ("0", "1"):
        sys.exit("Invalid SKIP_UPLOAD")
    if not args.prepare_only and os.getenv("SKIP_UPLOAD") != "1" and os.getenv("PRIVACY_STATUS") != "private":
        sys.exit("Upload requires explicit PRIVACY_STATUS=private")
    if os.getenv("PRIVATE_TEST_AUTO_REVIEW", "0") != "0":
        if (os.getenv("PRIVATE_TEST_AUTO_REVIEW") != "1" or args.resume is None
                or os.getenv("PRIVATE_TEST_JOB") != args.resume
                or os.getenv("SKIP_UPLOAD", "0") != "0"
                or os.getenv("PRIVACY_STATUS") != "private"):
            sys.exit("Private automated review requires --resume of exact PRIVATE_TEST_JOB and private upload")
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
        job.mkdir(mode=0o700)  # exclusive: a retry never overwrites a prior attempt
    else:
        JOBS.mkdir(exist_ok=True)
        if JOBS.is_symlink():
            sys.exit("Invalid jobs directory")
        job = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=JOBS))
    os.set_inheritable(fd, True)
    os.environ.update(PIPELINE_LOCK_FD=str(fd), PIPELINE_JOB=job.name,
                      PYTHON=sys.executable, RESUME="1" if args.resume is not None else "0",
                      RESUME_VISUAL="1" if args.continue_visual is not None else "0",
                      PREPARE_ONLY="1" if args.prepare_only else "0")
    if args.resume is None and args.continue_visual is None:
        print(f"JOB_CREATED: {job.name}", flush=True)
    os.execv("/bin/bash", ["bash", "scripts/stages.sh"])


if __name__ == "__main__":
    main()
