"""Provision fresh monitoring credentials on the worker; never print passwords."""
import os
from pathlib import Path
import secrets
import subprocess


if __name__ == "__main__":
    destination = Path("/opt/wbstatistic/monitoring/.env")
    if destination.exists():
        raise SystemExit("Monitoring configuration already exists")
    password = secrets.token_hex(32)
    grafana_password = secrets.token_urlsafe(32)
    result = subprocess.run(
        ["runuser", "-u", "postgres", "--", "psql", "-v", "ON_ERROR_STOP=1", "-d", "wbstatistic"],
        input=f"CREATE ROLE wb_monitor LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 5;"
              "GRANT pg_monitor TO wb_monitor; GRANT CONNECT ON DATABASE wbstatistic TO wb_monitor;",
        text=True, capture_output=True,
    )
    if result.returncode:
        raise SystemExit("Cannot provision monitoring role; secrets suppressed")
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write("GRAFANA_ADMIN_USER=admin\n"
                     f"GRAFANA_ADMIN_PASSWORD={grafana_password}\n"
                     "GRAFANA_ROOT_URL=https://77.91.115.226/\n"
                     f"POSTGRES_EXPORTER_DSN=postgresql://wb_monitor:{password}@127.0.0.1:5432/wbstatistic?sslmode=disable\n")
    print("Monitoring credentials created; PostgreSQL uses a monitoring-only role")
