"""The five video formats. One table, read by every stage, so videos do not share a template.

script.json carries "format". Old scripts have none and are treated as "object".
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class Format:
    parts: int
    words: tuple[int, int]      # per part; the whole script is checked against the 7-9 minute target
    images: int                 # different pictures per part
    moments: int                # visual changes per part, about one every 6 to 8 seconds
    opening: str                # which parts the intro pictures come from: all, middle or last
    accent: tuple[int, int, int]
    side: str                   # side of the thumbnail subject
    label: str | None           # what bubble_title holds and shows; None shows nothing
    brief: str                  # for choosing a story
    structure: str              # for writing it
    title: str
    ending: str
    grid: bool = False
    verdicts: bool = False


FORMATS = {
    "mystery": Format(
        6, (124, 139), 7, 11, "all", (214, 40, 40), "right",
        "a two or three word name for the clue in this part",
        "an unsolved disappearance, lost treasure, strange death or unexplained event with real, "
        "checkable clues",
        "An investigation. The intro states the unsolved question. Parts 1 to 5 each examine one clue "
        "that changes what the viewer believes; at least one clue must turn out to be misleading. "
        "Part 6 weighs the explanations, names the best supported one and says honestly what is "
        "still unknown.",
        "names the unsolved thing itself, without a colon",
        "leave the viewer with the one fact that no explanation covers, then ask which explanation "
        "they believe"),
    "person": Format(
        5, (148, 166), 8, 12, "middle", (240, 240, 240), "left",
        None,
        "one real person's extraordinary true story: a survivor, spy, explorer, prisoner or impostor",
        "One person's story told in five long scenes. The intro drops into the most dangerous "
        "moment. Part 1 goes back to who they were before. Stay close to this person: what they "
        "wanted, feared and decided. No lists, no chapter announcements, no lecture tone. Part 4 "
        "returns to the dangerous moment and passes it. Part 5 is the price they paid.",
        "is about the person and what happened to them, like the first line of a story",
        "end quietly on what remains of this person today. Do not ask for comments"),
    "countdown": Format(
        7, (106, 119), 6, 10, "last", (255, 176, 0), "right",
        "the time mark of this part, such as 'قبل الكارثة بيوم' or 'الساعة الثالثة فجرا'",
        "a disaster, battle, assassination or collapse whose final days or hours are documented",
        "A countdown. The intro shows the disaster already happening. Part 1 jumps back, and every "
        "part moves closer to it with a clear time mark and one decision or warning that was "
        "missed. Sentences get shorter as the moment approaches. Part 6 is the event itself. "
        "Part 7 is the first hours after it.",
        "contains a time, a number or a last moment",
        "name the single decision that could have prevented it, then ask what the viewer would "
        "have done"),
    "myth": Format(
        4, (185, 208), 10, 15, "all", (0, 170, 140), "left",
        "the claim being tested, in two to four words",
        "a famous subject surrounded by popular claims, some true and some false",
        "Myth or truth. Each of the four parts tests one popular claim: first make the strongest "
        "case for it, then bring the evidence, then give the verdict. The verdict is the last "
        "sentence of its part, because it is stamped on screen there; never tease the next claim "
        "after it, whatever the general rules say about leading on. The verdicts must not all "
        "be the same. Put the most surprising verdict last.",
        "challenges something most people believe",
        "sum up what is true in one sentence, then ask which claim they had believed",
        verdicts=True),
    "object": Format(
        8, (93, 104), 5, 8, "all", (201, 162, 75), "right",
        "the year or place of this stop",
        "one famous object, building, jewel, manuscript or monument that passed through many hands",
        "The life of one object. Follow it from hand to hand and place to place across time. Each "
        "part is one stop: who had it, what they did with it and why it left. The object itself "
        "is the main character.",
        "names the object and its strangest stop",
        "say where the object is today and what it has seen, then ask where it should be",
        grid=True),
}
VERDICTS = {"حقيقة": (0, 150, 90), "خرافة": (200, 30, 30), "غير محسوم": (200, 140, 0)}


def of(record: dict) -> Format:
    return FORMATS[record.get("format", "object")]


def story_keys(entries: list[dict]) -> list[str]:
    """sub0, sub1, ... in order, with nothing missing."""
    keys = [e["key"] for e in entries if e["key"].startswith("sub")]
    if keys != [f"sub{i}" for i in range(len(keys))] or not 4 <= len(keys) <= 8:
        raise ValueError("Missing story timeline")
    return keys


def choose(jobs: Path = Path("jobs")) -> str:
    """The format unused for longest. VIDEO_FORMAT forces one for a sample."""
    forced = os.getenv("VIDEO_FORMAT")
    if forced:
        if forced not in FORMATS:
            raise ValueError("Unknown VIDEO_FORMAT")
        return forced
    last: dict[str, float] = {}
    for path in jobs.glob("*/idea.json"):
        try:
            name = json.loads(path.read_text(encoding="utf-8")).get("format")
            last[name] = max(last.get(name, 0), path.stat().st_mtime)
        except (OSError, ValueError, AttributeError):
            continue
    return min(FORMATS, key=lambda name: last.get(name, 0))


def sequence(images: int, moments: int) -> list[tuple[int, bool]]:
    """(picture, close-up) per moment: every picture once in full, plus spread-out close-ups."""
    extra = moments - images
    if not 0 <= extra <= images:
        raise ValueError("A picture gives at most two moments")
    close = {(2 * k + 1) * images // (2 * extra) for k in range(extra)}
    return [(i, detail) for i in range(images) for detail in ((False, True) if i in close else (False,))]
