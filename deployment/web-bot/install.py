"""First isolated install on the confirmed bot host. Does not start polling."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys

RELEASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RELEASE))

from aiogram import Bot
from dotenv import dotenv_values
from web_bot.config import Settings

BASE = Path("/opt/primeseller-web-bot")
CONFIG = Path("/etc/primeseller-web-bot")
UNIT = Path("/etc/systemd/system/primeseller-web-client-bot.service")
OLD_APPS = [Path("/opt/wbstatistic/telegramBot"), Path("/opt/wbstatistic/adminTelegramBot")]


def legacy_snapshot():
    result = {"files": {}, "units": {}}
    for app in OLD_APPS:
        for path in [app / "main.py", app / ".env"]:
            result["files"][str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    for unit in ["wb-client-bot", "wb-admin-bot", "wb-worker-tunnel"]:
        path = Path("/etc/systemd/system") / (unit + ".service")
        result["files"][str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        result["units"][unit] = subprocess.check_output(
            ["systemctl", "show", unit, "-p", "MainPID", "-p", "ActiveState", "-p", "ActiveEnterTimestamp"], text=True).strip()
    return result


async def install(incoming):
    if os.geteuid() != 0 or socket.gethostname() != "vm-v3-nano":
        raise SystemExit("Unexpected user/host")
    if RELEASE.parent != BASE / "releases" or CONFIG.exists() or UNIT.exists() or (BASE / "current").exists():
        raise SystemExit("Unexpected release or existing installation; refusing overwrite")
    settings = Settings.from_file(incoming)
    if settings.backend_enabled or settings.backend_url or settings.backend_token.get_secret_value() or not settings.expected_username:
        raise SystemExit("Initial install requires identity guard and disabled private backend")
    identity_id = int(settings.token.get_secret_value().split(":", 1)[0])
    for app in OLD_APPS:
        token = dotenv_values(app / ".env").get("BOT_TOKEN")
        if not token or int(token.split(":", 1)[0]) == identity_id:
            raise SystemExit("Old bot token missing or new token belongs to an existing bot")
    bot = Bot(settings.token.get_secret_value())
    try:
        identity = await bot.get_me()
        webhook = await bot.get_webhook_info()
    finally:
        await bot.session.close()
    if identity.username != settings.expected_username or webhook.url:
        raise SystemExit("Bot identity/webhook changed; refusing deployment")
    before = legacy_snapshot()
    subprocess.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                    "--shell", "/usr/sbin/nologin", "pswebbot"], check=True)
    user = pwd.getpwnam("pswebbot")
    CONFIG.mkdir(mode=0o750)
    os.chown(CONFIG, 0, user.pw_gid)
    target = CONFIG / "web-client-bot.env"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(descriptor, "wb") as file:
        os.fchmod(file.fileno(), 0o640)
        os.fchown(file.fileno(), 0, user.pw_gid)
        file.write(Path(incoming).read_bytes())
    # Baseline has hashes and process metadata only, not old environment values.
    baseline = BASE / "legacy-baseline.json"
    with baseline.open("x") as file:
        os.chmod(baseline, 0o600)
        json.dump(before, file, indent=2)
    (BASE / "current").symlink_to(RELEASE)
    shutil.copyfile(RELEASE / "deployment/web-bot/primeseller-web-client-bot.service", UNIT)
    os.chmod(UNIT, 0o644)
    subprocess.run(["systemd-analyze", "verify", str(UNIT)], check=True)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    if legacy_snapshot() != before:
        raise SystemExit("Legacy service state changed; review before starting new bot")
    print(json.dumps({"installed": True, "username": identity.username, "bot_id": identity.id,
                      "polling_started": False, "legacy_unchanged": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--incoming-config", required=True)
    args = parser.parse_args()
    try:
        asyncio.run(install(args.incoming_config))
    except Exception as error:
        raise SystemExit("Install failed (" + type(error).__name__ + "); inspect installation state, no credentials printed") from None
