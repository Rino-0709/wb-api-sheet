"""Validate the NEW token through read-only Telegram methods; export only safe metadata."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aiogram import Bot
from web_bot.config import Settings


async def prepare(source, output):
    settings = Settings.from_file(source)
    if settings.backend_enabled or settings.backend_url or settings.backend_token.get_secret_value():
        raise SystemExit("Private backend must remain unconfigured for this initial deployment")
    bot = Bot(settings.token.get_secret_value())
    try:
        identity = await bot.get_me()
        webhook = await bot.get_webhook_info()
    finally:
        await bot.session.close()
    if not identity.username:
        raise SystemExit("New bot has no username")
    if settings.expected_username and settings.expected_username.lower() != identity.username.lower():
        raise SystemExit("Configured username does not match token identity")
    if webhook.url:
        raise SystemExit("Webhook already configured; no changes made")
    config = {
        "WEB_BOT_TOKEN": settings.token.get_secret_value(),
        "WEB_BOT_EXPECTED_USERNAME": identity.username,
        "WEB_BOT_SITE_URL": settings.site_url,
        "WEB_BOT_SUPPORT_USERNAME": settings.support_username,
        "WEB_BOT_BACKEND_ENABLED": "false",
        "WEB_BOT_BACKEND_URL": "",
        "WEB_BOT_BACKEND_TOKEN": "",
        "WEB_BOT_CHECKOUT_HOSTS": "",
    }
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
        file.write("# Generated dedicated website-bot config; never share or commit.\n")
        file.write("\n".join(key + "=" + json.dumps(value) for key, value in config.items()) + "\n")
    print(json.dumps({"bot_id": identity.id, "username": identity.username,
                      "webhook_present": False, "backend_enabled": False, "site_url": settings.site_url}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        asyncio.run(prepare(args.source, args.output))
    except Exception as error:
        raise SystemExit("Config preparation failed (" + type(error).__name__ + "); credential details suppressed") from None
