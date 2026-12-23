"""Historical schema remains {"topics": [str, ...]} including unknown metadata."""
import json
from pathlib import Path
import re
import unicodedata

STATE = Path("state/topics_used.json")
FLOORS = {"recognition": 7, "fresh_angle": 6, "watchability": 7}


def words(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", text.casefold()).replace("ـ", "")
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    tokens = set(re.findall(r"[^\W_]+", normalized))
    return tokens - set("a an the of in from and on to at for how why what was is story في من و".split()) or tokens


def overlaps(topic: str, used: list[str]) -> bool:
    left = words(topic)
    if not left:
        raise ValueError("Empty topic")
    for previous in used:
        right = words(previous)
        if not right:
            raise ValueError("Invalid topic history")
        common = len(left & right)
        if left == right or (common >= 2 and common / min(len(left), len(right)) >= .75):
            return True
    return False


def load_history() -> dict:
    data = json.loads(STATE.read_text(encoding="utf-8"))
    if not isinstance(data.get("topics"), list) or any(
            not isinstance(t, str) or not words(t) for t in data["topics"]):
        raise ValueError("Expected topic history")
    return data


def passes(scores: dict) -> bool:
    return all(type(scores.get(k)) in (int, float) and floor <= scores[k] <= 10
               for k, floor in FLOORS.items())
