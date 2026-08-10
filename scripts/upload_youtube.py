import json, pathlib
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

WORK = pathlib.Path("work")
TOKEN_PATH = pathlib.Path("secrets/youtube_token.json")

def get_credentials() -> Credentials:
    data = json.loads(TOKEN_PATH.read_text())
    creds = Credentials(
        token=None,
        refresh_token=data["refresh_token"],
        client_id=data["client_id"],
        client_secret=data["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    creds.refresh(Request())  # mint a fresh access token from the stored refresh token
    return creds

def main():
    script = json.loads((WORK / "script.json").read_text())
    idea = json.loads((WORK / "idea.json").read_text())

    youtube = build("youtube", "v3", credentials=get_credentials())

    body = {
        "snippet": {
            "title": script["video_title"],
            "description": script["description"],
            "tags": [idea["country"], idea["category"], "الوطن العربي", "MSA"],
            "categoryId": "27",  # Education
        },
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(WORK / "final_video.mp4"), chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Upload progress: {int(status.progress() * 100)}%")

    print(f"Uploaded: https://youtu.be/{response['id']}")
    (WORK / "upload_result.json").write_text(json.dumps(response, indent=2))

if __name__ == "__main__":
    main()
