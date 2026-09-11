"""Apply scoped bot credentials received as JSON on stdin on the bot server."""
import grp
import json
import os
from pathlib import Path
import sys
from dotenv import set_key


if __name__ == "__main__":
    data = json.load(sys.stdin)
    for name, folder, group in (("client", "telegramBot", "wbclient"),
                                ("admin", "adminTelegramBot", "wbadmin")):
        path = Path("/opt/wbstatistic") / folder / ".env"
        for key in ("DB_USER", "DB_PASSWORD", "BACKEND_API_KEY"):
            value = data[name][key]
            if not value:
                raise SystemExit("Empty credential")
            set_key(str(path), key, value)
        os.chown(path, 0, grp.getgrnam(group).gr_gid)
        os.chmod(path, 0o640)
    print("Both bots now use separate scoped credentials")
