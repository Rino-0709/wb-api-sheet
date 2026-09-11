"""Provision secrets and a local DB on a fresh Ubuntu worker, after key login is verified.

Run as root after extracting the tracked project to /opt/wbstatistic and
installing PostgreSQL. Refuses to replace an existing configuration/database.
Google credentials and public TLS routing are configured separately.
"""
import base64
import grp
import os
from pathlib import Path
import secrets
import subprocess


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def write_private(path, contents, group=0):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(contents)
    os.chown(path, 0, group)
    os.chmod(path, 0o640 if group else 0o600)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    app = Path("/opt/wbstatistic/sheetsStatistic")
    env_path = app / ".env"
    recovery = Path("/root/wbstatistic-bootstrap-secrets.txt")
    if env_path.exists() or recovery.exists():
        raise SystemExit("Refusing to replace existing secrets")
    existing = run("runuser", "-u", "postgres", "--", "psql", "-Atc",
                   "SELECT datname FROM pg_database WHERE datname='wbstatistic'",
                   capture_output=True).stdout.strip()
    if existing:
        raise SystemExit("Refusing to modify an existing database")
    if subprocess.run(["id", "wbstatistic"], capture_output=True).returncode:
        run("useradd", "--system", "--home-dir", "/opt/wbstatistic",
            "--shell", "/usr/sbin/nologin", "wbstatistic")
    group = grp.getgrnam("wbstatistic").gr_gid
    db_password = secrets.token_hex(32)
    api_key = secrets.token_hex(32)
    fernet = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    root_password = secrets.token_urlsafe(36)
    write_private(recovery, f"ROOT_PASSWORD={root_password}\nDB_PASSWORD={db_password}\n"
                  f"API_KEY={api_key}\nFERNET_KEY={fernet}\n")
    run("runuser", "-u", "postgres", "--", "psql", "-v", "ON_ERROR_STOP=1",
        input=f"CREATE ROLE wbstatistic_app LOGIN PASSWORD '{db_password}' "
              "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;\n"
              "CREATE DATABASE wbstatistic OWNER wbstatistic_app;\n",
        stdout=subprocess.DEVNULL)
    run("runuser", "-u", "postgres", "--", "psql", "-d", "wbstatistic", "-v", "ON_ERROR_STOP=1",
        input="REVOKE CREATE ON SCHEMA public FROM PUBLIC;\n", stdout=subprocess.DEVNULL)
    # Start from the checked-in example, never from a historical local .env.
    overrides = {
        "DB_HOST": "127.0.0.1", "DB_NAME": "wbstatistic", "DB_USER": "wbstatistic_app",
        "DB_PASSWORD": db_password, "FERNET_KEY": fernet, "API_KEY": api_key,
        "BOT_TOKEN": "", "HOST": "127.0.0.1",
        "GOOGLE_TOKEN_FILE": "google_token.json", "GOOGLE_CREDENTIALS_FILE": "google_oauth_client.json",
        "WORKER_INTERNAL_BASE_URL": "http://127.0.0.1:8000",
    }
    lines = []
    for line in (app / ".env.example").read_text().splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={overrides.pop(key)}" if key in overrides else line)
    lines.extend(f"{key}={value}" for key, value in overrides.items())
    run("chown", "-R", "root:wbstatistic", "/opt/wbstatistic")
    write_private(env_path, "\n".join(lines) + "\n", group)
    for directory in (app / "logs", app / ".cache", app / "tmp", Path("/var/log/wbstatistic")):
        directory.mkdir(parents=True, exist_ok=True)
        run("chown", "wbstatistic:wbstatistic", str(directory))
        directory.chmod(0o750)
    # systemd otherwise creates append-output files as root, preventing rotation.
    for name in ("sheets-worker.log", "sheets-worker.err.log"):
        path = Path("/var/log/wbstatistic") / name
        path.touch(exist_ok=True)
        run("chown", "wbstatistic:wbstatistic", str(path))
        path.chmod(0o640)
    Path("/opt/wbstatistic/backups/database").mkdir(parents=True, exist_ok=True, mode=0o700)
    run("chpasswd", input=f"root:{root_password}\n")
    print("Fresh database and secrets created; root password rotated. No secrets printed.")


if __name__ == "__main__":
    main()
