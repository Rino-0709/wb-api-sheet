#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${PROJECT_ROOT:-/opt/wbstatistic}"
MONITORING_DIR="$PROJECT_ROOT/monitoring"
WORKER_DIR="$PROJECT_ROOT/sheetsStatistic"
ENV_FILE="$MONITORING_DIR/.env"

cd "$MONITORING_DIR"

if [[ ! -f "$ENV_FILE" ]]; then
  GRAFANA_PASSWORD="$(openssl rand -base64 32 | tr '/+' '_-' | tr -d '\n')"
  export GRAFANA_PASSWORD
  python3 - "$WORKER_DIR/.env" "$ENV_FILE" <<'PY'
import os
import sys
from pathlib import Path
from urllib.parse import quote

source_path = Path(sys.argv[1])
target_path = Path(sys.argv[2])
values = {}
for raw_line in source_path.read_text(encoding="utf-8").splitlines():
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    values[key.strip()] = value.strip()

required = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
missing = [key for key in required if not values.get(key)]
if missing:
    raise SystemExit("Missing worker DB settings: " + ", ".join(missing))

ssl_query = "?sslmode=disable"
dsn = (
    "postgresql://"
    + quote(values["DB_USER"], safe="")
    + ":"
    + quote(values["DB_PASSWORD"], safe="")
    + "@"
    + values["DB_HOST"]
    + ":"
    + values["DB_PORT"]
    + "/"
    + quote(values["DB_NAME"], safe="")
    + ssl_query
)
target_path.write_text(
    "GRAFANA_ADMIN_USER=admin\n"
    f"GRAFANA_ADMIN_PASSWORD={os.environ['GRAFANA_PASSWORD']}\n"
    f"POSTGRES_EXPORTER_DSN={dsn}\n",
    encoding="utf-8",
)
PY
  chmod 600 "$ENV_FILE"
fi

docker compose pull
docker compose up -d

echo "Grafana user: admin"
echo "Grafana password: $(sed -n 's/^GRAFANA_ADMIN_PASSWORD=//p' "$ENV_FILE")"
