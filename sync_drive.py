"""
Sync transcripts and index.json to Google Drive for Supermemory ingestion.

Usage:
    python sync_drive.py

First run will open a browser for Google OAuth. Credentials are cached in
data/drive_token.json for subsequent runs.

Requires: pip install google-api-python-client google-auth-oauthlib
"""

import os
import json
from pathlib import Path

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

DATA_DIR = "data"
TRANSCRIPT_DIR = f"{DATA_DIR}/transcripts"
INDEX_FILE = f"{DATA_DIR}/index.json"
TOKEN_FILE = f"{DATA_DIR}/drive_token.json"
CREDENTIALS_FILE = f"{DATA_DIR}/drive_credentials.json"
DRIVE_FOLDER_NAME = "InTension Corpus"

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def get_drive_service():
    """Authenticate and return a Google Drive service."""
    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                print(f"Missing {CREDENTIALS_FILE}.")
                print("Download OAuth client credentials from Google Cloud Console:")
                print("  1. Go to https://console.cloud.google.com/apis/credentials")
                print("  2. Create an OAuth 2.0 Client ID (Desktop app)")
                print(f"  3. Download the JSON and save it as {CREDENTIALS_FILE}")
                return None
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    return build("drive", "v3", credentials=creds)


def get_or_create_folder(service, folder_name):
    """Find or create a folder in Drive root."""
    query = f"name='{folder_name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    results = service.files().list(q=query, spaces="drive", fields="files(id, name)").execute()
    files = results.get("files", [])

    if files:
        return files[0]["id"]

    folder_metadata = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    folder = service.files().create(body=folder_metadata, fields="id").execute()
    print(f"Created Drive folder: {folder_name}")
    return folder["id"]


def list_drive_files(service, folder_id):
    """List all files in a Drive folder. Returns {filename: file_id}."""
    files = {}
    page_token = None
    while True:
        results = service.files().list(
            q=f"'{folder_id}' in parents and trashed=false",
            spaces="drive",
            fields="nextPageToken, files(id, name, modifiedTime)",
            pageToken=page_token,
        ).execute()
        for f in results.get("files", []):
            files[f["name"]] = {"id": f["id"], "modifiedTime": f["modifiedTime"]}
        page_token = results.get("nextPageToken")
        if not page_token:
            break
    return files


def upload_file(service, local_path, folder_id, existing_file_id=None):
    """Upload or update a file in Drive."""
    filename = os.path.basename(local_path)
    media = MediaFileUpload(local_path, mimetype="text/plain", resumable=True)

    if existing_file_id:
        service.files().update(
            fileId=existing_file_id,
            media_body=media,
        ).execute()
    else:
        file_metadata = {
            "name": filename,
            "parents": [folder_id],
        }
        service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id",
        ).execute()


def sync():
    service = get_drive_service()
    if not service:
        return

    print(f"Syncing to Google Drive folder: {DRIVE_FOLDER_NAME}")

    folder_id = get_or_create_folder(service, DRIVE_FOLDER_NAME)
    existing = list_drive_files(service, folder_id)

    # Collect local files to sync
    local_files = {}

    # index.json
    if os.path.exists(INDEX_FILE):
        local_files["index.json"] = INDEX_FILE

    # All transcripts
    if os.path.isdir(TRANSCRIPT_DIR):
        for f in os.listdir(TRANSCRIPT_DIR):
            if f.endswith(".txt"):
                local_files[f] = os.path.join(TRANSCRIPT_DIR, f)

    uploaded = 0
    skipped = 0

    for filename, local_path in local_files.items():
        local_mtime = os.path.getmtime(local_path)

        if filename in existing:
            # Check if local is newer
            from datetime import datetime, timezone
            drive_mtime = datetime.fromisoformat(existing[filename]["modifiedTime"].replace("Z", "+00:00")).timestamp()
            if local_mtime <= drive_mtime:
                skipped += 1
                continue
            upload_file(service, local_path, folder_id, existing[filename]["id"])
            print(f"  Updated: {filename}")
        else:
            upload_file(service, local_path, folder_id)
            print(f"  Uploaded: {filename}")
        uploaded += 1

    # Delete files in Drive that don't exist locally
    deleted = 0
    for filename, info in existing.items():
        if filename not in local_files:
            service.files().delete(fileId=info["id"]).execute()
            print(f"  Deleted: {filename}")
            deleted += 1

    print(f"\nDone. {uploaded} uploaded, {skipped} unchanged, {deleted} deleted.")
    print(f"Drive folder: {DRIVE_FOLDER_NAME} ({len(local_files)} files)")


if __name__ == "__main__":
    sync()
