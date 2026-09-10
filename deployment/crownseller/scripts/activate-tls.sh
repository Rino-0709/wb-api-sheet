#!/usr/bin/env bash
set -euo pipefail

expected_ip="${CROWNSELLER_EXPECTED_IP:?set CROWNSELLER_EXPECTED_IP in /etc/default/crownseller-tls}"
domains=("crownseller.ru" "www.crownseller.ru" "api.crownseller.ru")

if certbot certificates 2>/dev/null | grep -q "Certificate Name: crownseller.ru"; then
  exit 0
fi

for domain in "${domains[@]}"; do
  resolved_ips="$(
    { getent ahostsv4 "$domain" 2>/dev/null || true; } |
      awk '{print $1}' |
      sort -u
  )"
  if ! grep -Fxq "$expected_ip" <<<"$resolved_ips"; then
    echo "$domain does not resolve to $expected_ip yet" >&2
    exit 0
  fi
done

certbot --nginx \
  --non-interactive \
  --agree-tos \
  --redirect \
  -d crownseller.ru \
  -d www.crownseller.ru \
  -d api.crownseller.ru

nginx -t
systemctl reload nginx
