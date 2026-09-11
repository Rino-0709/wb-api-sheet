#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="${PROJECT_ROOT:-/opt/wbstatistic}"
cd "$PROJECT_ROOT/monitoring"
if [[ ! -f .env ]]; then
  python3 scripts/provision.py
fi
docker compose config -q
docker compose pull
docker compose up -d
echo "Monitoring started on loopback. Configure HTTPS separately."
echo "Credentials are in $PROJECT_ROOT/monitoring/.env (root only); never print them."
