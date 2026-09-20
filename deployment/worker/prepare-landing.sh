#!/usr/bin/env bash
# Initial landing installation only; no DNS, certificate or backend changes.
set -euo pipefail
umask 022
stage=${1:?Usage: prepare-landing.sh /root/deploy-landing-TIMESTAMP RELEASE}
release=${2:?Release identifier required}
[[ "$stage" =~ ^/root/deploy-landing-[0-9-]+$ ]]
[[ "$release" =~ ^[0-9]{8}-[a-f0-9]{12}$ ]]
[[ $(id -u) == 0 && $(hostname) == 31562.example.ru ]]
ip -4 -o address show | grep -q '77.91.115.226/'
cd "$stage"
sha256sum --check landing.tar.gz.sha256
test ! -e /var/www/primeseller/current
test ! -e /etc/nginx/sites-available/primeseller-landing
test ! -L /etc/nginx/sites-enabled/zz-primeseller-landing
test ! -e "/var/www/primeseller/releases/$release"
systemctl is-active --quiet nginx wb-sheets-worker
curl --fail --silent --show-error https://api.primeseller.ru/sheets-api/health >/dev/null
curl --fail --silent --show-error https://77.91.115.226/login >/dev/null
mkdir -m 700 backup
nginx -T >backup/nginx-before.txt 2>&1
sha256sum /etc/nginx/sites-available/wb-monitoring \
  /etc/nginx/sites-available/primeseller-api \
  /etc/nginx/snippets/wb-sheets-api.conf >backup/protected.sha256
tar -tzf landing.tar.gz >backup/archive-files.txt
if grep -Eq '(^/|(^|/)\.\.(/|$)|(^|/)\.env($|/))' backup/archive-files.txt; then
    echo 'Unsafe archive path' >&2
    exit 1
fi
install -d -m 755 "/var/www/primeseller/releases/$release"
tar -xzf landing.tar.gz --no-same-owner --no-same-permissions \
  -C "/var/www/primeseller/releases/$release"
test -f "/var/www/primeseller/releases/$release/index.html"
find "/var/www/primeseller/releases/$release" -type d -exec chmod 755 {} +
find "/var/www/primeseller/releases/$release" -type f -exec chmod 644 {} +
ln -s "releases/$release" /var/www/primeseller/current
install -m 644 landing-bootstrap.nginx.conf /etc/nginx/sites-available/primeseller-landing
install -d -m 755 /var/www/acme/.well-known/acme-challenge
exec bash "$stage/activate-landing.sh" "$stage"
