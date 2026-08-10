"""Stage 8 — record the published topic so tomorrow's idea pass avoids it."""
import json
import os
import pathlib
import sys

WORK = pathlib.Path("work")
STATE = pathlib.Path("state/topics_used.json")


def add_topic(history: dict, topic: str) -> dict:
    """Idempotent: rerunning the pipeline's last step must not double-record a topic."""
    topics = history.setdefault("topics", [])
    if topic not in topics:
        topics.append(topic)
    return history


def write_atomic(path: pathlib.Path, payload: dict) -> None:
    """Write via a temp file + replace, so an interrupted run cannot leave a truncated
    topics list that the next run would silently read as empty."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_history() -> dict:
    if not STATE.exists() or STATE.stat().st_size == 0:
        return {"topics": []}
    return json.loads(STATE.read_text(encoding="utf-8"))


def main() -> None:
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))
    STATE.parent.mkdir(parents=True, exist_ok=True)

    history = load_history()
    before = len(history.get("topics", []))
    write_atomic(STATE, add_topic(history, idea["topic"]))
    after = len(load_history()["topics"])
    print(f"State updated: {after} topics recorded "
          f"({'added' if after > before else 'already present'}): {idea['topic'][:70]}")


def _self_check() -> None:
    """ponytail: the dedup and the atomic write are the whole point of this file."""
    import tempfile
    tmp = pathlib.Path(tempfile.mkdtemp()) / "topics_used.json"

    h = add_topic({"topics": []}, "a")
    assert h == {"topics": ["a"]}
    assert add_topic(h, "a") == {"topics": ["a"]}          # rerun does not duplicate
    assert add_topic(h, "b") == {"topics": ["a", "b"]}

    write_atomic(tmp, h)
    assert json.loads(tmp.read_text(encoding="utf-8")) == h
    assert not tmp.with_suffix(".json.tmp").exists()       # no leftover temp file
    write_atomic(tmp, add_topic(h, "ج"))                   # overwrite keeps unicode intact
    assert "ج" in json.loads(tmp.read_text(encoding="utf-8"))["topics"]
    print("update_state self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
