"""
Google Auth Diagnostic Script.

Run this to identify exactly why the service account is getting 403.
    python -m scripts.diagnose_google_auth

It will print a checklist with PASS/FAIL for each step.
"""

import json
import sys
import os

sys.path.insert(0, ".")


def step(label: str, ok: bool, detail: str = "") -> None:
    icon = "✅" if ok else "❌"
    print(f"  {icon}  {label}")
    if detail:
        print(f"       {detail}")


print("\n" + "=" * 60)
print("  Google Service Account Diagnostic")
print("=" * 60 + "\n")

# ── 1. Find the JSON key file ──────────────────────────────────────────────
from config import settings

sa_file = settings.google_service_account_file
abs_path = os.path.abspath(sa_file)
exists = os.path.isfile(abs_path)
step("Service account file found", exists, abs_path)
if not exists:
    print("\n❌ STOP: JSON key file not found at the path above.")
    print("   Fix: set GOOGLE_SERVICE_ACCOUNT_FILE in .env to the correct path.")
    sys.exit(1)

# ── 2. Parse JSON and print key fields ─────────────────────────────────────
print()
with open(abs_path, encoding="utf-8") as f:
    sa_data = json.load(f)

sa_type         = sa_data.get("type", "")
sa_project_id   = sa_data.get("project_id", "")
sa_client_email = sa_data.get("client_email", "")

step("JSON type is service_account", sa_type == "service_account", f"type={sa_type!r}")
print(f"\n  📋  Service account details:")
print(f"       project_id   : {sa_project_id}")
print(f"       client_email : {sa_client_email}")
print()
print("  ⚠️   Make sure the APIs are enabled in project:", sa_project_id)
print("       URL: https://console.cloud.google.com/apis/library?project=" + sa_project_id)
print()

# ── 3. Build credentials ────────────────────────────────────────────────────
try:
    from google.oauth2.service_account import Credentials
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(abs_path, scopes=scopes)
    step("Credentials loaded from JSON", True)
except Exception as e:
    step("Credentials loaded from JSON", False, str(e))
    sys.exit(1)

# ── 4. Discover Sheets API ──────────────────────────────────────────────────
try:
    from googleapiclient.discovery import build
    sheets_svc = build("sheets", "v4", credentials=creds, cache_discovery=False)
    step("Sheets API service built", True)
except Exception as e:
    step("Sheets API service built", False, str(e))
    sys.exit(1)

# ── 5. Try creating a minimal spreadsheet ──────────────────────────────────
print("\n  🔄  Attempting to create a test spreadsheet...")
try:
    result = sheets_svc.spreadsheets().create(
        body={"properties": {"title": "_wbstatistic_test_delete_me"}}
    ).execute()
    test_id = result["spreadsheetId"]
    step("Create spreadsheet", True, f"id={test_id}")

    # Clean up
    try:
        from googleapiclient.discovery import build as drive_build
        drive_svc = drive_build("drive", "v3", credentials=creds, cache_discovery=False)
        drive_svc.files().delete(fileId=test_id).execute()
        step("Cleanup (delete test sheet)", True)
    except Exception:
        print(f"       ⚠️  Could not auto-delete test sheet. Delete manually: https://docs.google.com/spreadsheets/d/{test_id}")

    print("\n" + "=" * 60)
    print("  ✅  ALL CHECKS PASSED — service account is working correctly!")
    print("=" * 60 + "\n")

except Exception as e:
    err_str = str(e)
    step("Create spreadsheet", False, err_str)

    print("\n" + "=" * 60)
    print("  ❌  DIAGNOSIS:")
    print("=" * 60)

    if "403" in err_str and "does not have permission" in err_str.lower():
        print("""
  The service account has credentials but Google is rejecting the API call.
  This means one of:

  A) Google Sheets API is NOT enabled in project: """ + sa_project_id + """

     Fix:
       1. Go to https://console.cloud.google.com/apis/library?project=""" + sa_project_id + """
       2. Search "Google Sheets API" → click Enable
       3. Search "Google Drive API" → click Enable
       4. Wait 1-2 minutes, then re-run this script.

  B) The APIs ARE enabled but in a DIFFERENT Google Cloud project.

     Fix: Make sure the project selected in Cloud Console matches:
       project_id = """ + sa_project_id + """

  C) (Rare) Your Google account has an org policy blocking service accounts.

     Fix: Check https://console.cloud.google.com/iam-admin/orgpolicies
          Look for policies blocking "iam.googleapis.com/serviceAccounts"
""")
    elif "401" in err_str or "invalid_grant" in err_str.lower():
        print("""
  The service account key is invalid or expired.
  Fix:
    1. Go to Google Cloud Console → IAM & Admin → Service Accounts
    2. Select your service account → Keys tab
    3. Delete the old key, create a new one (JSON format)
    4. Replace """ + sa_file + """ with the new file
""")
    elif "disabled" in err_str.lower():
        print("""
  The API is disabled for this project.
  Fix: https://console.cloud.google.com/apis/library?project=""" + sa_project_id)
    else:
        print(f"\n  Unexpected error: {err_str}")
