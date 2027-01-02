"""Run manually from the production root. Use --analytics to extend an existing login."""
from __future__ import annotations
import argparse
import json
import os
import pathlib
import tempfile

from config import CHANNEL_NAME

CLIENT_SECRET_PATH = pathlib.Path("secrets/client_secret.json")
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
ANALYTICS = "https://www.googleapis.com/auth/yt-analytics.readonly"
MANAGE = "https://www.googleapis.com/auth/youtube.force-ssl"  # lets publish.py make an approved video public


def channel(creds: object) -> str:
    from googleapiclient.discovery import build

    youtube = build("youtube", "v3", credentials=creds)
    rows = youtube.channels().list(part="snippet", mine=True).execute()["items"]
    if len(rows) != 1 or rows[0]["snippet"]["title"] != CHANNEL_NAME:
        raise ValueError("Expected only the configured channel")
    return rows[0]["id"]


def save(creds: object, scopes: list[str], expected: str | None, previous: bytes | None) -> None:
    if not creds.refresh_token or not set(scopes).issubset(creds.granted_scopes or []):
        raise ValueError("Missing refresh token or permissions")
    current = channel(creds)
    if expected is not None and current != expected:
        raise ValueError("Channel changed")
    payload = {k: getattr(creds, k) for k in ("refresh_token", "client_id", "client_secret")}
    with tempfile.NamedTemporaryFile(dir=TOKEN_PATH.parent, mode="w", delete=False) as tmp:
        path = pathlib.Path(tmp.name)
        try:
            json.dump(payload, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            if previous != (TOKEN_PATH.read_bytes() if TOKEN_PATH.exists() else None):
                raise RuntimeError("Token changed during consent")
            os.replace(path, TOKEN_PATH)
        finally:
            path.unlink(missing_ok=True)


def main() -> None:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    import truststore

    truststore.inject_into_ssl()
    parser = argparse.ArgumentParser()
    parser.add_argument("--analytics", action="store_true")
    args = parser.parse_args()
    previous = TOKEN_PATH.read_bytes() if TOKEN_PATH.exists() else None
    expected = None
    if previous is not None:
        if not args.analytics:
            raise FileExistsError("Login exists. Use --analytics to extend it.")
        old = json.loads(previous)
        client = json.loads(CLIENT_SECRET_PATH.read_text())["installed"]
        if old["client_id"] != client["client_id"]:
            raise ValueError("OAuth client changed")
        expected = channel(Credentials(token=None, token_uri="https://oauth2.googleapis.com/token",
                                       **{k: old[k] for k in ("client_id", "client_secret", "refresh_token")}))
    scopes = SCOPES + ([ANALYTICS, MANAGE] if args.analytics else [])
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), scopes)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                                  authorization_prompt_message=None, timeout_seconds=300)
    save(creds, scopes, expected, previous)
    print("YouTube permissions saved for", CHANNEL_NAME)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Authorization failed ({type(exc).__name__}). Check client, channel and scopes.") from None
