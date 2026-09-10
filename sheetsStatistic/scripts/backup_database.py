"""Create one low-impact, atomically replaced PostgreSQL backup."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from zoneinfo import ZoneInfo
from datetime import datetime

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import settings


BACKUP_DIR = Path("/opt/wbstatistic/backups/database")
LATEST_BACKUP = BACKUP_DIR / "wbstatistic_latest.dump"
CHECKSUM_FILE = BACKUP_DIR / "wbstatistic_latest.dump.sha256"
LOCK_FILE = Path("/run/lock/wbstatistic-db-backup.lock")
MOSCOW = ZoneInfo("Europe/Moscow")

MAX_LOAD_PER_CPU = 0.5
MAX_ACTIVE_DB_QUERIES = 4
MIN_FREE_BYTES = 1024**3


def _log(message: str) -> None:
    print(
        f"{datetime.now(MOSCOW).isoformat(timespec='seconds')} {message}",
        flush=True,
    )


def _pg_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PGHOST": settings.db_host,
            "PGPORT": str(settings.db_port),
            "PGDATABASE": settings.db_name,
            "PGUSER": settings.db_user,
            "PGPASSWORD": settings.db_password.get_secret_value(),
            "PGSSLMODE": settings.db_ssl_mode,
        }
    )
    if settings.db_ssl_ca_file:
        env["PGSSLROOTCERT"] = settings.db_ssl_ca_file
    return env


def _psql_scalar(sql: str, env: dict[str, str]) -> int:
    result = subprocess.run(
        ["psql", "--no-psqlrc", "--tuples-only", "--no-align", "--command", sql],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return int(result.stdout.strip() or "0")


def _is_today(path: Path, now: datetime) -> bool:
    if not path.is_file():
        return False
    modified = datetime.fromtimestamp(path.stat().st_mtime, MOSCOW)
    return modified.date() == now.date()


def _within_backup_window(now: datetime) -> bool:
    minutes = now.hour * 60 + now.minute
    return 6 * 60 <= minutes <= 10 * 60 + 14


def _defer(message: str, now: datetime) -> int:
    if now.hour >= 10:
        _log(f"ERROR: final backup attempt deferred: {message}")
        return 1
    _log(f"Backup deferred: {message}")
    return 0


def _check_server_load(now: datetime, env: dict[str, str]) -> int | None:
    cpu_count = max(os.cpu_count() or 1, 1)
    load_one = os.getloadavg()[0]
    max_load = max(1.0, cpu_count * MAX_LOAD_PER_CPU)
    if load_one > max_load:
        return _defer(
            f"1-minute load {load_one:.2f} exceeds threshold {max_load:.2f}",
            now,
        )

    active_queries = _psql_scalar(
        """
        SELECT count(*)
        FROM pg_stat_activity
        WHERE datname = current_database()
          AND pid <> pg_backend_pid()
          AND state = 'active'
        """,
        env,
    )
    if active_queries > MAX_ACTIVE_DB_QUERIES:
        return _defer(
            f"{active_queries} active PostgreSQL queries exceed threshold "
            f"{MAX_ACTIVE_DB_QUERIES}",
            now,
        )

    database_bytes = _psql_scalar(
        "SELECT pg_database_size(current_database())",
        env,
    )
    free_bytes = shutil.disk_usage(BACKUP_DIR).free
    required_bytes = max(MIN_FREE_BYTES, database_bytes * 3)
    if free_bytes < required_bytes:
        return _defer(
            f"only {free_bytes} bytes free, at least {required_bytes} required",
            now,
        )
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_file(path: Path) -> None:
    with path.open("rb") as source:
        os.fsync(source.fileno())


def create_backup(*, force: bool, ignore_window: bool) -> int:
    now = datetime.now(MOSCOW)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(BACKUP_DIR, 0o700)

    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _log("Another backup process is already running; skipping")
            return 0

        if not ignore_window and not _within_backup_window(now):
            _log("Outside the 06:00-10:14 MSK backup window; skipping")
            return 0
        if not force and _is_today(LATEST_BACKUP, now):
            _log("Today's verified backup already exists; skipping")
            return 0

        env = _pg_env()
        deferred = _check_server_load(now, env)
        if deferred is not None:
            return deferred

        temporary = BACKUP_DIR / f".wbstatistic_{os.getpid()}.dump.tmp"
        temporary.unlink(missing_ok=True)
        started = time.monotonic()
        _log("Starting low-priority PostgreSQL backup")

        try:
            subprocess.run(
                [
                    "nice",
                    "-n",
                    "15",
                    "ionice",
                    "-c",
                    "3",
                    "pg_dump",
                    "--format=custom",
                    "--compress=1",
                    "--no-owner",
                    "--no-privileges",
                    "--lock-wait-timeout=30s",
                    "--file",
                    str(temporary),
                ],
                env=env,
                check=True,
                timeout=4 * 60 * 60,
            )
            subprocess.run(
                ["pg_restore", "--list", str(temporary)],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=5 * 60,
            )
            os.chmod(temporary, 0o600)
            _fsync_file(temporary)

            checksum = _sha256(temporary)
            checksum_tmp = CHECKSUM_FILE.with_suffix(".sha256.tmp")
            checksum_tmp.write_text(
                f"{checksum}  {LATEST_BACKUP.name}\n",
                encoding="ascii",
            )
            os.chmod(checksum_tmp, 0o600)

            os.replace(temporary, LATEST_BACKUP)
            os.replace(checksum_tmp, CHECKSUM_FILE)
            directory_fd = os.open(BACKUP_DIR, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

        elapsed = time.monotonic() - started
        size_mb = LATEST_BACKUP.stat().st_size / (1024 * 1024)
        _log(
            f"Backup completed and verified: {LATEST_BACKUP} "
            f"({size_mb:.1f} MB, {elapsed:.1f}s)"
        )
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--force",
        action="store_true",
        help="Create a new backup even if today's backup already exists.",
    )
    parser.add_argument(
        "--ignore-window",
        action="store_true",
        help="Allow a manual run outside 06:00-10:14 MSK.",
    )
    args = parser.parse_args()
    try:
        return create_backup(
            force=args.force,
            ignore_window=args.ignore_window,
        )
    except Exception as exc:
        _log(f"ERROR: backup failed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
