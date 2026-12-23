"""Strict, explicit archive search anchors supplied with each fresh script."""
from __future__ import annotations

import re

# Generic settings and media terms cannot stand in for a historical subject/place.
GENERIC_PLACE = {"sunset", "sunrise", "skyline", "street", "city", "town", "village",
                 "fortress", "castle", "building", "landmark", "desert", "river",
                 "mountain", "market", "ruins", "old", "ancient", "historic", "historical",
                 "photo", "image", "picture", "scene", "flood", "earthquake"}
GENERIC_SUBJECT = {"sunset", "sunrise", "skyline", "street", "city", "town", "village",
                   "view", "photo", "image", "picture", "scene", "landmark", "old",
                   "ancient", "historic", "historical", "aerial", "architecture"}
# Underscores are word characters to regex \b, but Commons filenames often
# append `_version` to a year. Match digit boundaries instead.
YEAR = re.compile(r"(?<!\d)\d{3,4}(?!\d)")
PLACE = re.compile(r"[A-Z][A-Za-zÀ-ÿ'-]*(?: [A-Z][A-Za-zÀ-ÿ'-]*){0,2}\Z")
SUBJECT = re.compile(r"[A-Za-z][A-Za-z'-]*(?: [A-Za-z][A-Za-z'-]*){0,2}\Z")
# A case variant in Commons metadata must not turn another named place into
# generic prose: "Lisbon falls" is still a different location from Lisbon.
PLACE_SUFFIXES = {"falls", "city", "town", "village", "bay", "valley", "river",
                  "district", "province", "county", "region", "island", "islands",
                  "mountain", "mountains", "lake", "port", "heights", "beach", "cape"}


def whole(text: str, phrase: str) -> bool:
    return re.search(rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])", text,
                     flags=re.IGNORECASE) is not None


def place_match(text: str, place: str) -> bool:
    """Require a complete place after a location preposition.

    `Lisbon` must not match `Lisbon Falls`, and `New York` must match as a
    complete multiword name. Ordinary descriptive prose may start lowercase.
    """
    pattern = (rf"(?i:(?<![A-Za-z])(?:in|at|near)\s+(?:the\s+)?"
               rf"{re.escape(place)})(?=$|[^A-Za-z0-9_-])")
    matched = False
    for match in re.finditer(pattern, text):
        remainder = text[match.end():]
        following = re.match(r"\s+([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'-]*)(?=$|[^A-Za-zÀ-ÿ])",
                             remainder)
        if following and (following.group(1)[0].isupper()
                          or following.group(1).casefold() in PLACE_SUFFIXES):
            return False
        matched = True
    return matched


def validate(prompt: str, value: object) -> dict:
    if not isinstance(prompt, str) or not 8 <= len(prompt) <= 180:
        raise ValueError("Visual search prompt must be a concrete English phrase")
    if not isinstance(value, dict) or set(value) != {"subject_en", "place_en", "event_year"}:
        raise ValueError("Visual search needs explicit subject, place and event year")
    subject, place, year = value["subject_en"], value["place_en"], value["event_year"]
    if (not isinstance(subject, str) or not SUBJECT.fullmatch(subject)
            or any(token.casefold() in GENERIC_SUBJECT for token in subject.split())
            or not whole(prompt, subject)):
        raise ValueError("Visual subject is absent, ambiguous or generic")
    if (not isinstance(place, str) or not PLACE.fullmatch(place)
            or any(token.casefold() in GENERIC_PLACE for token in place.split())
            or not place_match(prompt, place)):
        raise ValueError("Visual place is absent, ambiguous or generic")
    if not whole(prompt, f"{subject} in {place}"):
        raise ValueError("Visual prompt must say '<subject> in <place>' explicitly")
    years = {int(token) for token in YEAR.findall(prompt)}
    if year is None:
        if years:
            raise ValueError("Visual prompt has a year but no explicit event year")
    elif type(year) is not int or not 1000 <= year <= 2099 or years != {year}:
        raise ValueError("Visual year must be 1000–2099 and match the prompt exactly")
    return {"subject_en": subject, "place_en": place, "event_year": year}
