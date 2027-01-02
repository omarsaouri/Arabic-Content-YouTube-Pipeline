"""Stage 8 — record the published topic so tomorrow's idea pass avoids it."""
import json
import pathlib
import sys

from jobs import require_job
from studio import metadata, write_atomic
from topics import STATE, load_history
from upload_youtube import LEDGER, confirmed, ledger


def add_topic(history: dict, topic: str) -> dict:
    """Idempotent: rerunning the pipeline's last step must not double-record a topic."""
    topics = history.setdefault("topics", [])
    if topic not in topics:
        topics.append(topic)
    return history


def record(job: pathlib.Path) -> None:
    entries = ledger()
    row = confirmed(entries, metadata(job))
    history = load_history()
    write_atomic(STATE, add_topic(history, row["topic"]))
    row["stage"] = "recorded"
    write_atomic(LEDGER, entries)
    print(f"Private upload recorded. Topics: {len(history['topics'])}")


def _self_check() -> None:
    """ponytail: the dedup and the atomic write are the whole point of this file."""
    import tempfile
    folder = tempfile.TemporaryDirectory(dir=".")
    tmp = pathlib.Path(folder.name) / "topics_used.json"

    h = add_topic({"topics": []}, "a")
    assert h == {"topics": ["a"]}
    assert add_topic(h, "a") == {"topics": ["a"]}          # rerun does not duplicate
    assert add_topic(h, "b") == {"topics": ["a", "b"]}

    write_atomic(tmp, h)
    assert json.loads(tmp.read_text(encoding="utf-8")) == h
    assert not tmp.with_suffix(".json.tmp").exists()       # no leftover temp file
    write_atomic(tmp, add_topic(h, "ج"))                   # overwrite keeps unicode intact
    assert "ج" in json.loads(tmp.read_text(encoding="utf-8"))["topics"]
    folder.cleanup()
    print("update_state self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        record(require_job())
