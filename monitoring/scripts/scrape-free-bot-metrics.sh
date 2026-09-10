#!/usr/bin/env bash
set -euo pipefail

HOST="${FREE_BOT_METRICS_HOST:?set FREE_BOT_METRICS_HOST for the current bot server}"
KEY="${FREE_BOT_METRICS_KEY:-/root/.ssh/wb_free_bot_metrics_ed25519}"
SERVICE_LABEL="${FREE_BOT_METRICS_SERVICE:-wb-prime-seller-rnp-bot}"
GROUP_LABEL="${FREE_BOT_METRICS_GROUP:-free-telegram-bot}"
OUT_DIR="${NODE_TEXTFILE_DIR:-/var/lib/node_exporter/textfile_collector}"
OUT_FILE="$OUT_DIR/wb_free_bot.prom"
TMP_FILE="$OUT_FILE.$$"

mkdir -p "$OUT_DIR"

if ssh \
  -i "$KEY" \
  -o IdentitiesOnly=yes \
  -o BatchMode=yes \
  -o StrictHostKeyChecking=accept-new \
  -o ConnectTimeout=10 \
  root@"$HOST" >"$TMP_FILE"; then
  mv "$TMP_FILE" "$OUT_FILE"
else
  cat >"$TMP_FILE" <<EOF
wb_remote_bot_up{service="$SERVICE_LABEL",host="$HOST",groupname="$GROUP_LABEL"} 0
wb_remote_bot_scrape_success{service="$SERVICE_LABEL",host="$HOST",groupname="$GROUP_LABEL"} 0
EOF
  mv "$TMP_FILE" "$OUT_FILE"
fi
