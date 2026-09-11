"""Fresh bot host provisioning. Read selected secrets as JSON from stdin.

Never pass secrets as CLI arguments. Refuses to replace existing configuration.
"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    root = Path("/opt/wbstatistic")
    recovery = Path("/root/wbstatistic-bots-secrets.txt")
    if recovery.exists() or any((root / name / ".env").exists() for name in ("telegramBot", "adminTelegramBot")):
        raise SystemExit("Refusing to overwrite existing secrets")
    data = json.load(sys.stdin)
    for key in ("client_token", "admin_token", "DB_PASSWORD", "API_KEY", "FERNET_KEY"):
        if not data.get(key):
            raise SystemExit("Missing required setting: " + key)
    for user in ("wbclient", "wbadmin", "wbtunnel"):
        if subprocess.run(["id", user], capture_output=True).returncode:
            run("useradd", "--system", "--create-home", "--shell", "/usr/sbin/nologin", user)
    common = {
        "DB_HOST": "127.0.0.1", "DB_PORT": "15432", "DB_NAME": "wbstatistic",
        "DB_USER": "wbstatistic_app", "DB_PASSWORD": data["DB_PASSWORD"],
        "DB_SSL_MODE": "disable", "DB_SSL_CA_FILE": "",
        "BACKEND_URL": "http://127.0.0.1:18000", "BACKEND_API_KEY": data["API_KEY"],
        "FERNET_KEY": data["FERNET_KEY"], "DEBUG": "false", "LOG_LEVEL": "INFO",
    }
    for name, user, overrides in (
        ("telegramBot", "wbclient", {"BOT_TOKEN": data["client_token"], "BOT_MODE": "free_rnp",
                                     "SUPPORT_USERNAME": data.get("support", "rino0709")}),
        ("adminTelegramBot", "wbadmin", {"BOT_TOKEN": data["admin_token"],
          "ADMIN_TELEGRAM_IDS": data.get("admin_ids", ""),
          "ADMIN_TELEGRAM_USERNAMES": data.get("admin_usernames", "rino0709"),
          "HEALTH_CHECK_URLS": "worker=http://127.0.0.1:18000/health"}),
    ):
        app = root / name
        values = common | overrides
        lines = []
        for line in (app / ".env.example").read_text().splitlines():
            key = line.split("=", 1)[0]
            lines.append(f"{key}={values.pop(key)}" if key in values else line)
        lines.extend(f"{key}={value}" for key, value in values.items())
        path = app / ".env"
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write("\n".join(lines) + "\n")
        run("chown", f"root:{user}", str(path))
        path.chmod(0o640)
        logs = app / "logs"
        logs.mkdir(exist_ok=True)
        run("chown", f"{user}:{user}", str(logs))
        logs.chmod(0o750)
    password = secrets.token_urlsafe(36)
    fd = os.open(recovery, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(f"HOST=193.109.69.88\nUSER=root\nROOT_PASSWORD={password}\n")
    run("chpasswd", input=f"root:{password}\n", text=True)
    print("Fresh bot configuration created; root password rotated; no secrets printed")


if __name__ == "__main__":
    main()
