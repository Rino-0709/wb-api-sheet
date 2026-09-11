"""Run from each bot directory with its venv and service UID. Read-only checks."""
import asyncio
from pathlib import Path
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(Path.cwd()))
from config import settings
from database.engine import engine
from sqlalchemy import text


async def database():
    try:
        async with engine.connect() as connection:
            row = (await connection.execute(text(
                "SELECT current_user, has_schema_privilege(current_user, 'public', 'CREATE'), "
                "has_database_privilege(current_user, current_database(), 'TEMP'), "
                "has_table_privilege(current_user, 'funnel_daily', 'SELECT')"
            ))).one()
            expected = "wb_bot_admin" if Path.cwd().name == "adminTelegramBot" else "wb_bot_client"
            assert row[0] == expected and not any(row[1:]), "Excess database privileges"
            assert not (await connection.execute(text(
                "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            ))).scalar()
            print("Database role is scoped, non-owner, no schema creation or analytics access:", row[0])
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(database())
    for key, expected in (("invalid", 403),
                          (settings.backend_api_key.get_secret_value(),
                           200 if Path.cwd().name == "adminTelegramBot" else 403)):
        request = urllib.request.Request(settings.backend_url + "/api/v1/admin/stats", headers={"X-API-Key": key})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        assert status == expected, "API role separation failed"
    print("API role separation and invalid-key rejection OK")
