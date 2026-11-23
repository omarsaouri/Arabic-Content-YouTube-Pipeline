"""Stage 7 — publish to YouTube. Private by default; going public is a human decision."""
import json
import os
import pathlib
import sys

import truststore
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

# Trust the OS certificate store (TLS-intercepting corporate proxy). Must run
# before any HTTPS context is built.
truststore.inject_into_ssl()

WORK = pathlib.Path("work")
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")

# Never default to "public": publishing is an explicit human opt-in after reviewing a
# real render. PRIVACY_STATUS in .env is the single place that can change it.
PRIVACY_STATUS = os.environ.get("PRIVACY_STATUS", "private")
ALLOWED_PRIVACY = {"private", "unlisted", "public"}
CATEGORY_ID = "27"        # Education
UPLOAD_COST_UNITS = 1600  # of the 10,000/day free quota
THUMBNAIL_PATH = WORK / "grid.png"   # the clean, caption-free opening grid shot


def get_credentials() -> Credentials:
    if not TOKEN_PATH.exists():
        raise FileNotFoundError(
            f"{TOKEN_PATH} not found — run the one-time OAuth consent flow "
            "(Plan.md §1) before the pipeline can upload.")
    data = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    creds = Credentials(
        token=None,
        refresh_token=data["refresh_token"],
        client_id=data["client_id"],
        client_secret=data["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    creds.refresh(Request())  # mint a fresh access token from the stored refresh token
    return creds


def build_body(script: dict, idea: dict, privacy: str) -> dict:
    if privacy not in ALLOWED_PRIVACY:
        raise ValueError(f"PRIVACY_STATUS must be one of {sorted(ALLOWED_PRIVACY)}, got {privacy!r}")
    return {
        "snippet": {
            "title": script["video_title"],
            "description": script["description"],
            "tags": [idea["country"], idea["category"], "الوطن العربي", "MSA"],
            "categoryId": CATEGORY_ID,
            "defaultAudioLanguage": "ar",
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }


def main() -> None:
    video = WORK / "final_video.mp4"
    if not video.exists():
        raise FileNotFoundError(f"missing {video} — render_final must run first")
    script = json.loads((WORK / "script.json").read_text(encoding="utf-8"))
    idea = json.loads((WORK / "idea.json").read_text(encoding="utf-8"))

    body = build_body(script, idea, PRIVACY_STATUS)
    print(f"Uploading as privacyStatus={body['status']['privacyStatus']} "
          f"(~{UPLOAD_COST_UNITS} of 10,000 daily quota units)")

    youtube = build("youtube", "v3", credentials=get_credentials())
    media = MediaFileUpload(str(video), chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    try:
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                print(f"Upload progress: {int(status.progress() * 100)}%")
    except HttpError as exc:
        # Deliberately no retry: another attempt costs a further 1,600 quota units,
        # and a quota/permission error will not resolve by trying again today.
        raise RuntimeError(f"YouTube upload failed ({exc.status_code}): {exc.reason}") from exc

    print(f"Uploaded: https://youtu.be/{response['id']} "
          f"[{body['status']['privacyStatus']}] {script['video_title']}")
    (WORK / "upload_result.json").write_text(json.dumps(response, indent=2), encoding="utf-8")
    set_thumbnail(youtube, response["id"])


def set_thumbnail(youtube, video_id: str) -> None:
    """Explicit custom thumbnail = the opening grid shot, so the thumbnail is always
    that first screen rather than whatever frame YouTube auto-picks.

    thumbnails.set requires a phone-verified channel; if that hasn't been done, this
    call 403s. This is a deliberate, named non-fatal carve-out (same shape as
    fetch_trending.py's) rather than a general fallback: the upload itself already
    succeeded, YouTube still shows some thumbnail without this, so log loud and move
    on rather than discarding an otherwise-successful publish over a cosmetic extra.
    """
    if not THUMBNAIL_PATH.exists():
        print(f"  skipping thumbnail: {THUMBNAIL_PATH} missing", file=sys.stderr)
        return
    try:
        youtube.thumbnails().set(
            videoId=video_id, media_body=MediaFileUpload(str(THUMBNAIL_PATH))).execute()
        print(f"  custom thumbnail set from {THUMBNAIL_PATH}")
    except HttpError as exc:
        print(f"  WARNING: could not set custom thumbnail ({exc.status_code}: {exc.reason}) — "
              "channel likely needs phone verification at youtube.com/verify; "
              "video published without a custom thumbnail", file=sys.stderr)


def _self_check() -> None:
    """ponytail: without burning quota, the thing worth asserting is that the privacy
    default cannot silently become public."""
    script = {"video_title": "t", "description": "d"}
    idea = {"country": "Oman", "category": "geography"}

    assert PRIVACY_STATUS != "public" or os.environ.get("PRIVACY_STATUS") == "public", \
        "public must come from the environment, never from the code default"
    assert build_body(script, idea, "private")["status"]["privacyStatus"] == "private"
    assert build_body(script, idea, "unlisted")["status"]["privacyStatus"] == "unlisted"

    global THUMBNAIL_PATH
    orig_thumb = THUMBNAIL_PATH
    THUMBNAIL_PATH = WORK / "_no_such_thumbnail.png"
    try:
        set_thumbnail(None, "fake-id")   # must skip quietly, never touch `youtube`
    finally:
        THUMBNAIL_PATH = orig_thumb
    for bad in ("Public", "", "everyone", None):
        try:
            build_body(script, idea, bad)
            raise AssertionError(f"expected ValueError for privacy={bad!r}")
        except ValueError:
            pass
    print(f"upload_youtube self-check ok (default privacyStatus={PRIVACY_STATUS})")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
