"""Bind the generated story and narration to a single locked job."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

FILES = ("idea.json", "script.json", "script_critique.json", "timeline.json", "voiceover.mp3")
RECORD = "prepared_inputs.json"


def _read_regular(path: Path) -> bytes:
    # A FIFO open blocks before fstat unless O_NONBLOCK is set. Regular files
    # are then checked through the descriptor before any content is read.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            raise ValueError(f"Unsafe or empty prepared input: {path.name}")
        with os.fdopen(os.dup(fd), "rb") as source:
            data = source.read()
        if os.fstat(fd).st_size != len(data):
            raise ValueError(f"Prepared input changed while reading: {path.name}")
        return data
    finally:
        os.close(fd)


def write_atomic(path: Path, payload: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False,
                                     mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            tmp.unlink(missing_ok=True)


def validate_critique(job: Path, idea_hash: str, script_hash: str) -> None:
    critique = json.loads(_read_regular(job / "script_critique.json"))
    if not isinstance(critique, dict) or critique.get("passed") is not True or critique.get("failing_axes") != []:
        raise ValueError("Prepared script critique has not passed")
    if (critique.get("script_sha256") != script_hash
            or critique.get("idea_sha256") != idea_hash):
        raise ValueError("Passing critique belongs to different script or idea")


def _hashes(job: Path) -> dict[str, str]:
    result = {name: hashlib.sha256(_read_regular(job / name)).hexdigest() for name in FILES}
    validate_critique(job, result["idea.json"], result["script.json"])
    return result


def save(job: Path) -> None:
    if job.is_symlink() or not job.is_dir() or (job / RECORD).exists() or (job / RECORD).is_symlink():
        raise ValueError("Unsafe job or existing prepared input record")
    payload = {"schema": 1, "job": job.name, "sha256": _hashes(job)}
    fd, temp_name = tempfile.mkstemp(prefix=".prepared-", dir=job)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(payload, output, sort_keys=True, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, job / RECORD)
        directory = os.open(job, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def validate(job: Path) -> None:
    if job.is_symlink() or not job.is_dir():
        raise ValueError("Unsafe prepared job")
    record = json.loads(_read_regular(job / RECORD))
    if (not isinstance(record, dict) or set(record) != {"schema", "job", "sha256"}
            or record["schema"] != 1 or record["job"] != job.name
            or record["sha256"] != _hashes(job)):
        raise ValueError("Prepared inputs changed or belong to another job")


if __name__ == "__main__":
    from config import WORK
    import sys
    if sys.argv[1:] == ["save"]:
        save(WORK)
    elif sys.argv[1:] == ["validate"]:
        validate(WORK)
    elif sys.argv[1:] == ["validate-critique"]:
        idea, script = (hashlib.sha256(_read_regular(WORK / name)).hexdigest()
                        for name in ("idea.json", "script.json"))
        validate_critique(WORK, idea, script)
    else:
        raise SystemExit("Use save, validate or validate-critique")
