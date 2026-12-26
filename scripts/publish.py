"""Make one uploaded video public, only after the owner approved that exact video (D2).

Usage: publish.py VIDEO_ID --owner-approved
Needs the permission granted by `setup_youtube_oauth.py --analytics`.
"""
from __future__ import annotations

import sys

from prepared_inputs import write_atomic
from upload_youtube import LEDGER, connect, ledger

# videos.update replaces the whole status part, so every writable field is sent back.
KEEP = ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids")


def publish(video_id: str, youtube: object) -> None:
    entries = ledger()
    row = next((r for r in entries.values() if r.get("id") == video_id), None)
    if row is None or row["stage"] != "recorded":
        raise ValueError("Not a finished upload in this pipeline's ledger")
    items = youtube.videos().list(part="status", id=video_id).execute()["items"]
    if len(items) != 1 or items[0]["status"].get("uploadStatus") != "processed":
        raise ValueError("YouTube has not finished processing this video")
    current = items[0]["status"]
    if current["privacyStatus"] != "public":
        status = {k: current[k] for k in KEEP if k in current}
        status |= {"privacyStatus": "public", "containsSyntheticMedia": True}
        reply = youtube.videos().update(part="status", body={"id": video_id, "status": status}).execute()
        if reply["status"]["privacyStatus"] != "public":
            raise RuntimeError("YouTube kept the video private")
    row["published"] = True  # the upload receipt itself stays as it was
    write_atomic(LEDGER, entries)
    print(f"Public: https://youtu.be/{video_id}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] != "--owner-approved":
        raise SystemExit(__doc__)
    try:
        publish(sys.argv[1], connect()[0])
    except Exception as exc:
        # Google errors can contain token material or URLs.
        raise SystemExit(f"Publish stopped ({type(exc).__name__}: "
                         f"{exc if isinstance(exc, (ValueError, RuntimeError)) else 'check permissions'})") from None
