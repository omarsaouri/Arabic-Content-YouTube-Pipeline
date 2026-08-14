"""One-time human step (TRK 98) — run this yourself, once, to mint secrets/youtube_token.json.

Not part of run_pipeline.sh: this opens a browser for you to click "Allow" on your own
Google account, which cannot be scripted or automated. See the setup steps in the
handoff message this script prints on FileNotFoundError, or ask Claude Code for them.
"""
import json
import pathlib
import sys

import truststore
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

truststore.inject_into_ssl()

CLIENT_SECRET_PATH = pathlib.Path("secrets/client_secret.json")
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",  # fetch_trending.py's videos.list
]


def main() -> None:
    if not CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError(
            f"{CLIENT_SECRET_PATH} not found — download the OAuth Client ID JSON from "
            "Google Cloud Console (APIs & Services > Credentials) and save it there first."
        )
    if TOKEN_PATH.exists():
        print(f"{TOKEN_PATH} already exists — delete it first if you want to re-authorize.")
        sys.exit(1)

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), SCOPES)
    creds = flow.run_local_server(port=0)  # opens your browser for the consent screen

    TOKEN_PATH.write_text(
        json.dumps(
            {
                "refresh_token": creds.refresh_token,
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    TOKEN_PATH.chmod(0o600)

    # Confirm which channel this token can now upload to.
    youtube = build("youtube", "v3", credentials=creds)
    resp = youtube.channels().list(part="snippet", mine=True).execute()
    channel = resp["items"][0]["snippet"]["title"] if resp.get("items") else "(no channel found)"
    print(f"Saved {TOKEN_PATH} (chmod 600). Authorized channel: {channel}")


if __name__ == "__main__":
    main()
