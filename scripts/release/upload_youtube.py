"""Private-only insert. Persist intent before sending, never retry an uncertain insert."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

from jobs import require_job
from review_gate import require_insert_review
from studio import metadata, thumbnail, verify, write_atomic
from topics import load_history, overlaps

TOKEN_PATH = Path("secrets/youtube_token.json")
LEDGER = Path("state/uploads.json")


def build_body(script: dict, idea: dict, privacy: str) -> dict:
    if privacy != "private":
        raise ValueError("Only explicit private uploads are allowed")
    return {
        "snippet": {
            "title": script["video_title"],
            "description": script["description"],
            "tags": [idea["country"], idea["category"], "الوطن العربي", "MSA"],
            "categoryId": "27",
            "defaultAudioLanguage": "ar",
        },
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},
    }


def connect() -> tuple:
    import truststore
    truststore.inject_into_ssl()
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    data = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    creds = Credentials(token=None, token_uri="https://oauth2.googleapis.com/token",
                        **{k: data[k] for k in ("refresh_token", "client_id", "client_secret")})
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds), MediaFileUpload


def ledger() -> dict:
    if not LEDGER.exists():
        return {}
    entries = json.loads(LEDGER.read_text(encoding="utf-8"))
    for row in entries.values():
        if row["stage"] not in ("pending", "confirmed", "recorded") or not row["video_sha256"]:
            raise ValueError("Invalid upload ledger")
        if row["stage"] != "pending" and not valid_receipt(row):
            raise ValueError("Invalid private receipt")
    return entries


def valid_receipt(response: dict) -> bool:
    return (isinstance(response, dict) and isinstance(response.get("id"), str)
            and bool(re.fullmatch(r"[a-zA-Z0-9_-]{11}", response["id"]))
            and response.get("status", {}).get("privacyStatus") == "private")


def confirmed(entries: dict, info: dict) -> dict:
    row = entries[info["job"]]
    if (row["stage"] == "pending" or not valid_receipt(row)
            or any(row[k] != info[k] for k in ("topic", "video_sha256"))):
        raise RuntimeError("Uncertain or changed job. Reconcile in Studio before continuing.")
    return row


def upload(job: Path) -> None:
    if os.getenv("SKIP_UPLOAD", "0") != "0":
        raise ValueError("Upload disabled")
    info = metadata(job)
    body = build_body(info, info, os.getenv("PRIVACY_STATUS"))
    bundle = job / "studio"
    verify(bundle, info)
    entries = ledger()
    receipt = job / "upload_result.json"
    if job.name in entries:
        row = confirmed(entries, info)
        write_atomic(receipt, row)
        print("Already uploaded privately. Skipping insert.")
        return
    if receipt.exists() or any(r["stage"] != "recorded" for r in entries.values()):
        raise RuntimeError("Reconcile unfinished upload before another insert")
    if (any(r["video_sha256"] == info["video_sha256"] for r in entries.values())
            or overlaps(info["topic"], load_history()["topics"] + [r["topic"] for r in entries.values()])):
        raise RuntimeError("Duplicate video or topic")
    require_insert_review(job, info)
    youtube, media = connect()
    request = youtube.videos().insert(part="snippet,status", body=body,
                                      media_body=media(str(bundle / "video.mp4"), chunksize=-1, resumable=True))
    row = {"stage": "pending", "topic": info["topic"], "video_sha256": info["video_sha256"]}
    entries[job.name] = row
    write_atomic(LEDGER, entries)
    # Single chunk, no automatic retry even for ambiguous transport errors.
    _, response = request.next_chunk(num_retries=0)
    if not valid_receipt(response):
        raise RuntimeError("Private upload unconfirmed. Reconcile manually.")
    row.update(stage="confirmed", id=response["id"], status={"privacyStatus": "private"})
    write_atomic(LEDGER, entries)
    write_atomic(receipt, row)
    print("Private upload confirmed", row["id"])
    try:
        youtube.thumbnails().set(videoId=row["id"],
                                 media_body=media(str(thumbnail(bundle, "thumbnail.png")))).execute(num_retries=0)
    except Exception as exc:
        # Existing thumbnail exception. Never retry an insert or edit an old upload.
        print(f"WARNING: custom thumbnail failed ({type(exc).__name__})", file=sys.stderr)


def _self_check() -> None:
    data = dict(country="Oman", category="history", video_title="t", description="d")
    assert build_body(data, data, "private")["status"]["privacyStatus"] == "private"
    for value in (None, "", "public", "unlisted", "Private"):
        try:
            build_body(data, data, value)
        except ValueError:
            continue
        raise AssertionError("Unsafe privacy setting")
    print("upload_youtube self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        try:
            upload(require_job())
        except Exception as exc:
            # Google errors can contain token material, URLs or response bodies.
            raise SystemExit(f"Upload stopped ({type(exc).__name__}). Check private ledger before retry.") from None
