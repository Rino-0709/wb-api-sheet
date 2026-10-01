"""First install only, run as root on the explicitly confirmed worker host.

Creates isolated OS/DB credentials, NOT business tables or rows. No WB/Google
calls. Stops if an installation already exists; rotation is a separate action.
Never prints a secret. All generated secret files stay outside the release.
"""
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import socket
import subprocess
from datetime import datetime, timedelta, timezone

ROLE = "primeseller_web_readonly"
CONFIG = Path("/etc/primeseller-web")
ACCESS = Path("/root/primeseller-web-pilot-access.json")


def sql(statement):
    result = subprocess.run(
        ["runuser", "-u", "postgres", "--", "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", "wbstatistic"],
        input=statement, text=True, capture_output=True,
    )
    if result.returncode:
        # SQL can contain a generated password; don't echo psql's diagnostic.
        raise RuntimeError("Database provisioning failed; inspect role state before retrying.")
    return result.stdout.strip()


def private_file(path, text, group=None):
    with path.open("x", encoding="utf-8") as file:
        os.chmod(path, 0o640 if group is not None else 0o600)
        if group is not None:
            os.chown(path, 0, group)
        file.write(text)


def main():
    if os.geteuid() != 0 or socket.gethostname() != "31562.example.ru":
        raise SystemExit("Unexpected host/user; no changes made.")
    if CONFIG.exists() or ACCESS.exists() or sql(f"SELECT 1 FROM pg_roles WHERE rolname='{ROLE}'"):
        raise SystemExit("Existing provisioning found; refusing to replace credentials.")
    if sql("SELECT count(*) FROM public.user_sheets") != "6":
        raise SystemExit("Cabinet set changed; re-review access scopes before provisioning.")
    owners = json.loads(sql("""
        SELECT json_agg(t) FROM (
          SELECT telegram_id AS owner, min(id) AS reference, array_agg(id ORDER BY id) AS cabinets
          FROM public.user_sheets GROUP BY telegram_id ORDER BY min(id)
        ) t
    """))
    if [o["cabinets"] for o in owners] != [[1, 2], [3, 4, 5, 6]]:
        raise SystemExit("Owner scopes changed; review before granting access.")
    try:
        user = pwd.getpwnam("primeseller-web")
    except KeyError:
        subprocess.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                        "--shell", "/usr/sbin/nologin", "primeseller-web"], check=True)
        user = pwd.getpwnam("primeseller-web")
    password = secrets.token_hex(32)
    cursor_secret = secrets.token_hex(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    grants, access = [], []
    for owner in owners:
        token = secrets.token_urlsafe(48)
        organization = "org_" + secrets.token_hex(8)
        grants.append({
            "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "organization_id": organization,
            "organization_name": "Pilot owner " + str(owner["reference"]),
            "user_id": "usr_" + secrets.token_hex(8), "display_name": "Pilot user",
            "owner_telegram_id": owner["owner"], "cabinet_ids": owner["cabinets"], "expires_at": expires,
        })
        access.append({"organization_id": organization, "cabinet_ids": [f"cab_{i}" for i in owner["cabinets"]],
                       "token": token, "expires_at": expires})
    CONFIG.mkdir(mode=0o750)
    os.chown(CONFIG, 0, user.pw_gid)
    # Save recovery credentials before altering the DB so failures are recoverable.
    private_file(CONFIG / "web-api.env", "\n".join([
        f"WEB_API_DATABASE_URL=postgresql://{ROLE}:{password}@127.0.0.1:5432/wbstatistic",
        f"WEB_API_GRANTS_FILE={CONFIG}/grants.json", f"WEB_API_CURSOR_SECRET={cursor_secret}",
        "WEB_API_CORS_ORIGINS=*", "",
    ]), user.pw_gid)
    private_file(CONFIG / "grants.json", json.dumps({"grants": grants}, indent=2), user.pw_gid)
    private_file(ACCESS, json.dumps({"base_url": "https://api.primeseller.ru/api/web/v1", "accounts": access}, indent=2))
    sql(f"""
      BEGIN;
      CREATE ROLE {ROLE} LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 4;
      ALTER ROLE {ROLE} SET default_transaction_read_only = on;
      ALTER ROLE {ROLE} SET statement_timeout = '10s';
      ALTER ROLE {ROLE} SET lock_timeout = '1s';
      GRANT CONNECT ON DATABASE wbstatistic TO {ROLE};
      GRANT USAGE ON SCHEMA public TO {ROLE};
      COMMIT;
    """)
    sql(Path(__file__).with_name("readonly_privileges.sql").read_text())
    print("Provisioned read-only role and two isolated 7-day access grants. Secrets were NOT printed.")


if __name__ == "__main__":
    main()
