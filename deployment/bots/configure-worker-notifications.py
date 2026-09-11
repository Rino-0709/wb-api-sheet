"""Run as root from the worker app directory; selected secrets arrive on stdin."""
import json
import os
import grp
import sys
from dotenv import set_key


if __name__ == "__main__":
    token = json.load(sys.stdin)["client_token"]
    if not token:
        raise SystemExit("Missing client token")
    set_key(".env", "BOT_TOKEN", token)
    os.chown(".env", 0, grp.getgrnam("wbstatistic").gr_gid)
    os.chmod(".env", 0o640)
    print("Worker Telegram notifications configured; token not printed")
