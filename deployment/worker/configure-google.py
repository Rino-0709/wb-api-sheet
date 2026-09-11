"""Validate supplied Google resources without modifying them, then configure IDs.

Run from sheetsStatistic using its venv as the deployment administrator.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from dotenv import set_key
from googleapiclient.discovery import build
from services.sheets.auth import _get_credentials


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("template")
    parser.add_argument("folder")
    args = parser.parse_args()
    drive = build("drive", "v3", credentials=_get_credentials(), cache_discovery=False)
    for resource_id, mime, capability in (
        (args.template, "application/vnd.google-apps.spreadsheet", "canCopy"),
        (args.folder, "application/vnd.google-apps.folder", "canAddChildren"),
    ):
        item = drive.files().get(
            fileId=resource_id, supportsAllDrives=True,
            fields="id,name,mimeType,trashed,capabilities(canCopy,canAddChildren)",
        ).execute()
        if item.get("trashed") or item["mimeType"] != mime:
            raise RuntimeError("Google resource is deleted or has the wrong type")
        if not item.get("capabilities", {}).get(capability):
            raise RuntimeError("Google account lacks the required resource permission")
        print("Validated:", item["id"], item["name"])
    for key, value in (
        ("MASTER_TEMPLATE_SPREADSHEET_ID", args.template),
        ("CLIENT_STARTER_SPREADSHEET_ID", args.template),
        ("DRIVE_FOLDER_ID", args.folder),
    ):
        set_key(".env", key, value)
    print("Google IDs configured; no spreadsheets were created or modified")


if __name__ == "__main__":
    main()
