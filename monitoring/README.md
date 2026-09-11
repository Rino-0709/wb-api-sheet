# WB Statistic monitoring

The stack runs Grafana, Prometheus, node-exporter, process-exporter, and
postgres-exporter. All listeners bind to `127.0.0.1` by default.

## Active deployment (2026-09-11)

The stack runs on RU `77.91.115.226` in `/opt/wbstatistic/monitoring`.
Grafana 13.2.1: https://77.91.115.226/d/wbstatistic-overview/
Only Nginx 80/443 is public. HTTP serves ACME challenges or redirects to HTTPS;
database, worker API, Prometheus and exporter ports remain on loopback.
This does NOT expose the worker API for Apps Script.

Anonymous access and signup are disabled. Grafana has its own login; the link
in admin bot `/grafana`, `/start` and `/help` contains no credentials. Recovery
credentials are root-only in `.env` and copied to the protected local directory
`C:\Users\spehl\WBStatistic-Access\grafana.env`. Do not log or commit this file.
Use individual Grafana accounts when giving additional administrators access.

Fresh deployment uses `scripts/provision.py`, creating `wb_monitor` with
`pg_monitor`/CONNECT, not the worker's database credentials. Then run
`tools/deploy-monitoring.sh`. Never run the provisioning script over existing
configuration. Prometheus retains up to 30 days, with a 5 GB TSDB retention limit.
The datasource and dashboard are provisioned from the tracked files.

Bot counters come from NL `193.109.69.88` via a dedicated `wbmetrics` SSH account
whose source-restricted key forces `scripts/export-bots.py`. It reports only fixed
service health, CPU and memory counters; it cannot read client records or execute
arbitrary commands. On RU `wb-bot-metrics.timer` runs `collect-bots.py` each minute
using `/root/wb-monitoring/key` and a pinned host key. This replaces the historical
`scrape-free-bot-metrics.sh` deployment path. The collector does not use bot API keys.

## HTTPS renewal

Certbot 5.8.0 lives in `/opt/certbot`. The IP certificate uses Let's Encrypt's
shortlived profile; `wb-monitoring-cert.timer` checks renewal every six hours
and reloads Nginx after renewal. Keep port 80 reachable for HTTP-01 validation.
`certbot renew --dry-run --no-random-sleep-on-renew` succeeded during deployment.
Install the tracked `nginx/ip-bootstrap.conf` for initial issuance, then
`nginx/ip-https.conf` after certificate `monitoring-ip` exists. Login requests
are rate-limited. The old hostname-based templates are alternatives, not deployed.

IP certificate setup reference:
https://letsencrypt.org/2026/03/11/shorter-certs-certbot
Grafana version reference: https://grafana.com/grafana/download?edition=oss

## Verification

Run `scripts/verify.py` using the worker venv. It checks authenticated dashboard
access, anonymous rejection, all five Prometheus targets, PostgreSQL and both bots.
Also check `docker compose ps`, `systemctl list-timers wb-monitoring-cert.timer`
and `journalctl -u wb-bot-metrics -u wb-monitoring-cert`.

Prometheus alert rules are loaded, but no Alertmanager/Telegram delivery is wired
for these rules. Existing admin-bot health notifications are separate. This stack
shows metrics and alert state, not application logs or database client records.
