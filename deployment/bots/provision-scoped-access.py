"""Run on the worker as root with its venv, from sheetsStatistic.

Create separate non-owner bot roles and API credentials. Never print secrets.
"""
import grp
import json
import os
from pathlib import Path
import secrets
import subprocess
from dotenv import set_key

TABLES = {
    "client": "users subscriptions payments delayed_notification worker_node client_account client_secret admin_contact admin_event client_spreadsheet client_subscription client_payment cabinet_notification cabinet_daily_digest".split(),
    "admin": "users subscriptions worker_node client_account client_spreadsheet client_subscription client_payment admin_contact admin_event admin_alert_snooze client_sync_job".split(),
}


def sql(command):
    result = subprocess.run(["runuser", "-u", "postgres", "--", "psql", "-v", "ON_ERROR_STOP=1", "-d", "wbstatistic"],
                            input=command, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError("Database provisioning failed; no SQL secrets printed")


if __name__ == "__main__":
    recovery = Path("/root/wb-bot-scoped-access.json")
    if recovery.exists():
        raise SystemExit("Scoped credentials already exist; refusing to rotate implicitly")
    credentials = {name: {"DB_USER": "wb_bot_" + name, "DB_PASSWORD": secrets.token_hex(32),
                          "BACKEND_API_KEY": secrets.token_hex(32)} for name in TABLES}
    fd = os.open(recovery, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(credentials, stream)
    sql("REVOKE CONNECT, TEMPORARY ON DATABASE wbstatistic FROM PUBLIC;")
    for name, tables in TABLES.items():
        config = credentials[name]
        role = config["DB_USER"]
        password = config["DB_PASSWORD"]
        sql(f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 30;"
            f"GRANT CONNECT ON DATABASE wbstatistic TO {role};"
            f"GRANT USAGE ON SCHEMA public TO {role};")
        for table in tables:
            sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{table} TO {role};"
                "DO $$ DECLARE seq text; BEGIN "
                f"FOR seq IN SELECT pg_get_serial_sequence('public.{table}', column_name) "
                f"FROM information_schema.columns WHERE table_schema='public' AND table_name='{table}' LOOP "
                f"IF seq IS NOT NULL THEN EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE %s TO {role}', seq); END IF; "
                "END LOOP; END $$;")
        set_key(".env", name.upper() + "_BOT_API_KEY", config["BACKEND_API_KEY"])
    os.chown(".env", 0, grp.getgrnam("wbstatistic").gr_gid)
    os.chmod(".env", 0o640)
    print("Separate bot roles and API credentials provisioned; master signing key unchanged")
