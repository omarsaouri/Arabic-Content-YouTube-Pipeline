"""Make uploaded videos public: Tuesday and Friday at 18:00 Casablanca.

publish.py --auto                     fill the next slot with the best-judged private video
publish.py VIDEO_ID --owner-approved  put this exact video in the next free slot
Automatic since 2 January 2027 by owner decision; the hub's `publish` project runs --auto daily.
To stop a scheduled video, make it private in YouTube Studio: it is never picked again.
Needs the permission granted by `setup_youtube_oauth.py --analytics`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import statistics
import sys
import urllib.request
from zoneinfo import ZoneInfo

from jobs import JOBS, acquire
from prepared_inputs import write_atomic
from upload_youtube import LEDGER, connect, ledger

SLOT_DAYS, SLOT_HOUR, ZONE = (1, 4), 18, ZoneInfo("Africa/Casablanca")  # Tuesday, Friday
# videos.update replaces the whole status part, so every writable field is sent back.
KEEP = ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids")


def next_slot(now: datetime, taken: set[str]) -> str:
    """First free slot at least an hour away, as the UTC time YouTube expects."""
    day = now.astimezone(ZONE)
    while True:
        slot = day.replace(hour=SLOT_HOUR, minute=0, second=0, microsecond=0)
        value = slot.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if slot.weekday() in SLOT_DAYS and slot - now >= timedelta(hours=1) and value not in taken:
            return value
        day += timedelta(days=1)


def score(job: str) -> tuple[float, float] | None:
    """Mean of the judges' final scores (1-5); the idea's watchability breaks a tie."""
    try:
        critique = json.loads((JOBS / job / "script_critique.json").read_text(encoding="utf-8"))
        idea = json.loads((JOBS / job / "idea.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None  # an old job folder was removed
    final = [s for verdict in critique["round2"].values() for s in verdict["scores"].values()]
    return (statistics.mean(final), idea.get("watchability_score", 0)) if critique["passed"] else None


def auto(youtube: object, now: datetime) -> str | None:
    """Fill the next slot if it is empty. YouTube, not the ledger, says what is still private."""
    rows = {job: r for job, r in ledger().items() if r["stage"] == "recorded"}
    ids, live = [r["id"] for r in rows.values()], {}
    for start in range(0, len(ids), 50):
        reply = youtube.videos().list(part="status", id=",".join(ids[start:start + 50])).execute()
        live |= {item["id"]: item["status"] for item in reply["items"]}
    slot = next_slot(now, set())
    due = datetime.fromisoformat(slot)
    if any(s.get("publishAt") and datetime.fromisoformat(s["publishAt"]) == due for s in live.values()):
        print(f"{slot} already has a video")
        return None
    # Left out: deleted or already public on YouTube, scheduled before, or without a judge score.
    waiting = {r["id"]: score(job) for job, r in rows.items() if not r.get("publish_at")
               and live.get(r["id"], {}).get("privacyStatus") == "private"
               and live[r["id"]].get("uploadStatus") == "processed" and not live[r["id"]].get("publishAt")}
    ranked = sorted(((s, video) for video, s in waiting.items() if s), reverse=True)
    for (judges, watch), video in ranked:
        print(f"{video} judges {judges:.2f} watchability {watch}")
    if not ranked:
        print("No private video is waiting")
        return None
    publish(ranked[0][1], youtube, now, slot)
    return ranked[0][1]


def tell_owner(text: str) -> None:
    """Phone alert. A failed alert never changes the result."""
    try:
        url = re.search(r"(?m)^\s*(?:export\s+)?NTFY_WEBHOOK_URL=[\"']?(https://[^\s\"']+)", Path(".env").read_text())
        if url:
            urllib.request.urlopen(urllib.request.Request(
                url[1], text.encode(), {"Title": "Video scheduled"}), timeout=15).close()
    except (OSError, ValueError) as exc:
        print(f"WARNING: phone alert not sent ({type(exc).__name__})", file=sys.stderr)


def publish(video_id: str, youtube: object, now: datetime | None = None, slot: str | None = None) -> None:
    entries = ledger()
    row = next((r for r in entries.values() if r.get("id") == video_id), None)
    if row is None or row["stage"] != "recorded":
        raise ValueError("Not a finished upload in this pipeline's ledger")
    items = youtube.videos().list(part="status", id=video_id).execute()["items"]
    if len(items) != 1 or items[0]["status"].get("uploadStatus") != "processed":
        raise ValueError("YouTube has not finished processing this video")
    current = items[0]["status"]
    if current["privacyStatus"] == "public" or row.get("publish_at"):
        raise ValueError("This video is already public or scheduled")
    slot = slot or next_slot(now or datetime.now(timezone.utc),
                             {r["publish_at"] for r in entries.values() if r.get("publish_at")})
    status = {k: current[k] for k in KEEP if k in current}
    status |= {"privacyStatus": "private", "publishAt": slot, "containsSyntheticMedia": True}
    reply = youtube.videos().update(part="status", body={"id": video_id, "status": status}).execute()
    if not reply["status"].get("publishAt"):
        raise RuntimeError("YouTube did not accept the publish time")
    row["publish_at"] = slot
    write_atomic(LEDGER, entries)
    print(f"Scheduled for {slot}: https://youtu.be/{video_id}")


if __name__ == "__main__":
    if sys.argv[1:] != ["--auto"] and (len(sys.argv) != 3 or sys.argv[2] != "--owner-approved"):
        raise SystemExit(__doc__)
    try:
        held = acquire()  # the nightly run writes the same ledger
        channel = connect()[0]
        if sys.argv[1] == "--auto":
            if video := auto(channel, datetime.now(timezone.utc)):
                tell_owner(f"Goes public at the next Tuesday or Friday, 18:00: https://youtu.be/{video}\n"
                           "To stop it, make it private in YouTube Studio.")
        else:
            publish(sys.argv[1], channel)
    except Exception as exc:
        # Google errors can contain token material or URLs.
        raise SystemExit(f"Publish stopped ({type(exc).__name__}: "
                         f"{exc if isinstance(exc, (ValueError, RuntimeError)) else 'check permissions'})") from None
