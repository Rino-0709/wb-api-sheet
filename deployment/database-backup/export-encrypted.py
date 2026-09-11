"""Forced SSH command: expose only metadata or encrypted bytes of the latest dump."""
import json
import os
from pathlib import Path
import subprocess

DUMP = Path("/opt/wbstatistic/backups/database/wbstatistic_latest.dump")
RECIPIENT = Path("/root/wb-backup/recipient.txt")


if __name__ == "__main__":
    command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    if command == "info":
        stat = DUMP.stat()
        print(json.dumps({"mtime_ns": stat.st_mtime_ns, "size": stat.st_size}))
    elif command == "download":
        subprocess.run(["age", "-r", RECIPIENT.read_text().strip(), str(DUMP)], check=True)
    else:
        raise SystemExit("Only info and download are allowed")
