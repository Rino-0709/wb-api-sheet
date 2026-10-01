"""Safe deployment checks. Never getUpdates, sendMessage or modify legacy bots."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

RELEASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RELEASE))
from aiogram import Bot
from web_bot.config import Settings


def readable(user, path):
    return subprocess.run(["runuser", "-u", user, "--", "test", "-r", str(path)], check=False).returncode == 0


async def verify():
    if os.geteuid() != 0 or socket.gethostname() != "vm-v3-nano":
        raise SystemExit("Unexpected user/host")
    spec = importlib.util.spec_from_file_location("web_bot_installer", Path(__file__).with_name("install.py"))
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    baseline = json.loads(Path("/opt/primeseller-web-bot/legacy-baseline.json").read_text())
    assert installer.legacy_snapshot() == baseline, "Old service files or process state changed"
    config = Path("/etc/primeseller-web-bot/web-client-bot.env")
    settings = Settings.from_file(str(config))
    assert not settings.backend_enabled and not settings.backend_url and not settings.backend_token.get_secret_value()
    assert readable("pswebbot", config)
    for app in installer.OLD_APPS:
        assert not readable("pswebbot", app / ".env"), "New user can read old credentials"
    for user in ["wbclient", "wbadmin", "nobody"]:
        assert not readable(user, config), "Other user can read new credentials"
    assert subprocess.check_output(["systemctl", "is-active", "primeseller-web-client-bot"], text=True).strip() == "active"
    assert subprocess.check_output(["systemctl", "is-enabled", "primeseller-web-client-bot"], text=True).strip() == "enabled"
    bot = Bot(settings.token.get_secret_value())
    try:
        identity = await bot.get_me()
        webhook = await bot.get_webhook_info()
        commands = await bot.get_my_commands()
    finally:
        await bot.session.close()
    assert identity.username == settings.expected_username and not webhook.url
    assert {c.command for c in commands} == {"start", "help", "support", "cancel"}
    print(json.dumps({"username": identity.username, "url": "https://t.me/" + identity.username,
                      "legacy_unchanged": True, "config_permissions_isolated": True, "backend_enabled": False,
                      "unit_active_enabled": True, "telegram_commands_registered": True,
                      "site_url": settings.site_url}))


if __name__ == "__main__":
    try:
        asyncio.run(verify())
    except Exception as error:
        raise SystemExit("Verification failed (" + type(error).__name__ + "); credentials suppressed") from None
