"""Read-only deployment checks, run from each bot directory using its venv."""
import asyncio
import json
from pathlib import Path
import sys
import urllib.request

sys.path.insert(0, str(Path.cwd()))
from config import settings
from database.engine import engine
from sqlalchemy import text


async def check_database():
    try:
        async with engine.connect() as connection:
            assert (await connection.execute(text("SELECT 1"))).scalar() == 1
        print("Database connection OK")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_database())
    request = urllib.request.Request(
        settings.backend_url + ("/api/v1/admin/stats" if Path.cwd().name == "adminTelegramBot"
                                else "/api/v1/sheets/cabinets/0"),
        headers={"X-API-Key": settings.backend_api_key.get_secret_value()},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
        json.load(response)
    print("Authenticated backend access OK")
    try:
        with urllib.request.urlopen(
            "https://api.telegram.org/bot" + settings.bot_token.get_secret_value() + "/getMe",
            timeout=20,
        ) as response:
            result = json.load(response)
        assert result["ok"]
    except Exception:
        raise SystemExit("Telegram check failed (credential details suppressed)") from None
    print("Telegram identity: @" + result["result"]["username"])
