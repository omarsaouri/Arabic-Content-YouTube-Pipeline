"""Schedule one uploaded video, only after the owner approved that exact video (D2).

Usage: publish.py VIDEO_ID --owner-approved
It goes public by itself in the next free slot: Tuesday or Friday, 18:00 Casablanca.
Needs the permission granted by `setup_youtube_oauth.py --analytics`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sys
from zoneinfo import ZoneInfo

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


def publish(video_id: str, youtube: object, now: datetime | None = None) -> None:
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
    slot = next_slot(now or datetime.now(timezone.utc),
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
    if len(sys.argv) != 3 or sys.argv[2] != "--owner-approved":
        raise SystemExit(__doc__)
    try:
        publish(sys.argv[1], connect()[0])
    except Exception as exc:
        # Google errors can contain token material or URLs.
        raise SystemExit(f"Publish stopped ({type(exc).__name__}: "
                         f"{exc if isinstance(exc, (ValueError, RuntimeError)) else 'check permissions'})") from None
