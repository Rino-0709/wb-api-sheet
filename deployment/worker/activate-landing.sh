#!/usr/bin/env bash
# Activate or resume the prepared HTTP site; never change the backend.
set -euo pipefail
stage=${1:?Private deployment directory required}
[[ "$stage" =~ ^/root/deploy-landing-[0-9-]+$ ]]
[[ $(id -u) == 0 && $(hostname) == 31562.example.ru ]]
ip -4 -o address show | grep -q '77.91.115.226/'
cd "$stage"
test ! -L /etc/nginx/sites-enabled/zz-primeseller-landing
test ! -e /etc/nginx/sites-enabled/zz-primeseller-landing
cmp landing-bootstrap.nginx.conf /etc/nginx/sites-available/primeseller-landing
sha256sum --check backup/protected.sha256
worker_pid=$(systemctl show wb-sheets-worker --property MainPID --value)
rollback() {
    rm -f /etc/nginx/sites-enabled/zz-primeseller-landing
    nginx -t && systemctl reload nginx
    echo 'Landing activation failed; site disabled, files retained.' >&2
}
trap rollback ERR
ln -s /etc/nginx/sites-available/primeseller-landing /etc/nginx/sites-enabled/zz-primeseller-landing
nginx -t
systemctl reload nginx
# Reload is graceful: old workers may answer for a short time.
ready=false
for attempt in {1..20}; do
    if curl --fail --silent --show-error -H 'Host: primeseller.ru' http://127.0.0.1/ >backup/served-index.html \
      && cmp -s /var/www/primeseller/current/index.html backup/served-index.html; then
        ready=true
        break
    fi
    sleep 0.5
done
test "$ready" = true
curl --fail --silent --show-error -H 'Host: www.primeseller.ru' http://127.0.0.1/ >backup/served-www.html
cmp /var/www/primeseller/current/index.html backup/served-www.html
curl --fail --silent --show-error https://api.primeseller.ru/sheets-api/health >/dev/null
curl --fail --silent --show-error https://77.91.115.226/login >/dev/null
sha256sum --check backup/protected.sha256
test "$worker_pid" = "$(systemctl show wb-sheets-worker --property MainPID --value)"
trap - ERR
echo 'Prepared HTTP landing. DNS and apex TLS are still pending.'
