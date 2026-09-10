"""
One-time OAuth2 authentication setup.

Run this once to authenticate with your Google account and create token.json:
    python -m scripts.auth_setup

A browser window will open. Log in with the Google account that will OWN all
spreadsheets. After approval, token.json is saved and all future API calls
use it automatically (silently refreshed).
"""

import sys
import os

sys.path.insert(0, ".")

from config import settings

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def main() -> None:
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("ERROR: google-auth-oauthlib is not installed.")
        print("Run:  pip install google-auth-oauthlib")
        sys.exit(1)

    credentials_file = settings.google_credentials_file
    if not os.path.isfile(credentials_file):
        print(f"\nERROR: OAuth2 credentials file not found: {os.path.abspath(credentials_file)}")
        print("\nTo create it:")
        print("  1. Go to https://console.cloud.google.com/apis/credentials")
        print("  2. Click 'Create Credentials' → 'OAuth 2.0 Client ID'")
        print("  3. Application type: Desktop app")
        print("  4. Download the JSON file")
        print(f"  5. Save it as: {os.path.abspath(credentials_file)}")
        sys.exit(1)

    print("\nOpening browser for Google authentication...")
    print("Log in with the Google account that will own the spreadsheets.\n")

    flow = InstalledAppFlow.from_client_secrets_file(credentials_file, _SCOPES)
    creds = flow.run_local_server(port=0)

    token_file = settings.google_token_file
    with open(token_file, "w", encoding="utf-8") as f:
        f.write(creds.to_json())

    print(f"\n✅  Authentication successful!")
    print(f"   Token saved to: {os.path.abspath(token_file)}")
    print(f"\nNext step:")
    print(f"   python -m scripts.create_master_template")


if __name__ == "__main__":
    main()
