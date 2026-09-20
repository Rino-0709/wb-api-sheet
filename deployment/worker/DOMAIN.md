# PrimeSeller API domain

## Deployed 2026-09-20

- `api.primeseller.ru` A -> `77.91.115.226`, worker host `31562.example.ru`.
- `bots.primeseller.ru` A -> `193.109.69.88`, bot host `vm-v3-nano`.
- Public workbook base URL: `https://api.primeseller.ru/sheets-api`.
- Health: `https://api.primeseller.ru/sheets-api/health`.
- The apex website and future web-app API are not deployed by this change.

The landing was subsequently prepared on this server, separately from the API;
its public DNS switch and HTTPS are pending. See [LANDING.md](LANDING.md).

DNS was verified locally and API DNS resolution was verified on both servers.
The bot host has no public HTTP application: both bots use Telegram polling and
the existing restricted SSH tunnel to the worker. Its domain is reserved for
future endpoints; no webhook, web server, open API port or domain certificate
was added there. The tunnel and its pinned SSH identity remain unchanged.

## Nginx and certificates

`domain-api.nginx.conf` is installed as `/etc/nginx/sites-available/primeseller-api`,
enabled via `/etc/nginx/sites-enabled/zz-primeseller-api`. Keep this link after
`wb-monitoring` in include order: the existing IP virtual host must remain the
default TLS host for clients connecting by IP without SNI. Do not replace or
redirect the old IP endpoint while existing Apps Script caches may use it.

The domain host includes the existing `wb-sheets-api.conf` allowlist. Everything
else, including Grafana, metrics, bot/admin routes and `/sheets-api/api/v1/sheets/create`,
returns 404. HTTP redirects to HTTPS with 308, except the ACME challenge path.

Certificate: `/etc/letsencrypt/live/api.primeseller.ru/`, issued by Let's Encrypt
using the existing `/opt/certbot/bin/certbot` and `/var/www/acme` webroot. Initial
expiry: 2026-12-19. The existing enabled `wb-monitoring-cert.timer` runs `certbot
renew` for all certificates every six hours and reloads Nginx after renewal;
despite its historical name it also renews the API domain certificate.

Initial setup on a verified target:

1. Back up Nginx configuration and the worker `.env` to a root-only directory.
2. Install `domain-bootstrap.nginx.conf` as the domain site, enable with the
   `zz-primeseller-api` link, validate `nginx -t`, reload Nginx.
3. Issue the certificate using the existing ACME account:

```bash
/opt/certbot/bin/certbot certonly --webroot -w /var/www/acme \
  -d api.primeseller.ru --cert-name api.primeseller.ru \
  --non-interactive --agree-tos --keep-until-expiring
```

4. Install `domain-api.nginx.conf`, validate Nginx, reload, and verify both URLs
   with normal certificate verification (never `curl -k`).
5. Check automatic renewal:

```bash
/opt/certbot/bin/certbot renew --cert-name api.primeseller.ru \
  --dry-run --no-random-sleep-on-renew
```

## Workbook and worker settings

`switch-public-api-url.py` runs from the worker directory with its venv as root.
It defaults to dry-run. It validates every existing workbook URL before writing,
requires a new private backup file for `--apply`, changes only each workbook's
`SHEETS_API_BASE_URL` value cell, then updates that setting in `.env`, preserving
file ownership/mode and checking that no other environment values changed.
The helper does not recreate tables, alter report data, rotate keys or call WB.

```bash
cd /opt/wbstatistic/sheetsStatistic
.venv/bin/python ../deployment/worker/switch-public-api-url.py
.venv/bin/python ../deployment/worker/switch-public-api-url.py --apply \
  --backup /root/PRIVATE_DEPLOY_DIRECTORY/workbook-urls.json
systemctl restart wb-sheets-worker
```

The apply step is not transactional across Google workbooks. If interrupted,
inspect the backup and current URL cells, keep both endpoints available, and
rerun with a new backup path; already switched cells are skipped. A concurrent
operator URL edit causes the helper to stop rather than overwrite it.

Both current workbooks were updated and read back successfully. Apps Script may
continue using the old URL for up to six hours because of DocumentCache. New
workbooks receive the domain URL from the worker. No Apps Script source edit or
trigger reinstallation is required.

## Verification and rollback

Verified after installation:

- Nginx syntax, valid TLS and HTTP 200 health via both domain and legacy IP.
- Two authenticated read-only `manual-inputs/load` requests via the domain, one
  per current cabinet, without changing data or invoking WB.
- Missing-key workbook POST rejected with 403; private routes return 404.
- Certificate renewal dry-run succeeded; renewal timer enabled and active.
- Client bot DB/API/Telegram identity checks passed; both bots and tunnel active.
- Previous IP virtual host and shared route allowlist hashes unchanged.

Root-only rollback material: `/root/deploy-domain-20260920/` on worker. It includes
the old worker environment, IP Nginx site, route allowlist, and `workbook-urls.json`
with only URL-cell backups (no workbook credentials).

For rollback, restore only `SHEETS_API_BASE_URL` from the backup, not the entire
environment if other settings have since changed. Restore the backed-up URL cells
and restart the worker. Keep domain HTTPS active for at least the Apps Script
cache lifetime after switching back; do not remove its virtual host immediately.
Do not reset DB request budgets or recreate workbooks as part of rollback.

Reference: [Certbot webroot and renewal documentation](https://eff-certbot.readthedocs.io/en/latest/using.html).
