"""Persist the single explicit private trial identity before any generation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import uuid

STATE = Path("state/private-test.json")


def trial_job() -> str:
    STATE.parent.mkdir(exist_ok=True)
    if STATE.is_symlink():
        raise ValueError("Private trial state cannot be a symlink")
    if not STATE.exists():
        job = "private-" + uuid.uuid4().hex
        payload = json.dumps({"schema": 1, "job": job}) + "\n"
        try:
            fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            directory = os.open(STATE.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    data = json.loads(STATE.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"schema", "job"} or data["schema"] != 1
            or not isinstance(data["job"], str)
            or not re.fullmatch(r"private-[0-9a-f]{32}", data["job"])):
        raise ValueError("Invalid private trial state; do not replace or clear it")
    return data["job"]


if __name__ == "__main__":
    print(trial_job())
