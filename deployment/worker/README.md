# Worker service account

## WB service traffic (2026-10-05)

Worker patch `a173081` is deployed on `77.91.115.226`, with
`WB_SERVICE_LIMITS_ENABLED=true` and the service secret stored only in its `.env`.
Basic seller tokens use service authentication; BrandMart's Personal token does
not send `X-Client-Secret`. The dispatcher ticks every 10 seconds; stored quota
deadlines and workbook rebuild frequency were preserved. Bots and separate web
API were not restarted. See [audit and rollout](../../docs/WB_SERVICE_LIMITS_AUDIT.md)
for verification limits, the exact backup path and rollback instructions.

## Public API domain (2026-09-20)

Apps Script now uses `https://api.primeseller.ru/sheets-api`. The worker setting
and both existing workbook URL cells were updated; credentials were not rotated.
The IP-based endpoint remains live for compatibility. Bot/admin API routes are
still private behind the SSH tunnel. See [DOMAIN.md](DOMAIN.md) for configuration,
certificate renewal, checks and rollback. Historical setup notes below describe
the initial IP deployment; do not rerun `enable-sheets-api.py` to switch domains.

## Current installation (2026-09-11)

- Confirmed server: `77.91.115.226`, Ubuntu 24.04, PostgreSQL 16.
- Application: `/opt/wbstatistic/sheetsStatistic`; systemd: `wb-sheets-worker`.
- Database: `wbstatistic`; app role: `wbstatistic_app` (not a superuser).
- API listens on `127.0.0.1:8000`; PostgreSQL on `127.0.0.1:5432`.
- Firewall allows SSH only. Password SSH is disabled; fail2ban is enabled.
- SSH key: `~/.ssh/wb_rnp_prod_2026`; no key material belongs in Git.
- Runtime configuration was generated from `.env.example`, not a legacy `.env`.
- Root-only recovery secrets: `/root/wbstatistic-bootstrap-secrets.txt`.
- Google OAuth access was verified for template
  `1WfX6tytRmS6IT3vsJufHv04wX4Yhm3GTLpfFTgEzpuU` and folder
  `1S1J0UIPD7KUPfmrGHqShLO5QO7ItuHOJ`. No test client tables were created.
- Bots are installed separately on `193.109.69.88`; see `deployment/bots`.
- Bot credentials and restricted SSH networking are configured. An encrypted
  off-server backup is retained on that host; restore was verified.
- Public HTTPS and an actual end-to-end client provisioning test remain pending.

Check health without exposing credentials over public HTTP:

```bash
ssh -i ~/.ssh/wb_rnp_prod_2026 root@77.91.115.226 \
  'curl --fail http://127.0.0.1:8000/health'
```

For local API access, keep this SSH tunnel open (local port 18000):

```bash
ssh -N -i ~/.ssh/wb_rnp_prod_2026 -L 127.0.0.1:18000:127.0.0.1:8000 root@77.91.115.226
```

## Fresh server helpers

After installing PostgreSQL, Python venv support, and extracting tracked files
to `/opt/wbstatistic`, `bootstrap-fresh.py` creates random runtime secrets,
the unprivileged role/user, writable directories, and rotates the root password.
Verify key-based SSH independently BEFORE running it. It refuses existing
configuration/databases and is NOT a migration or a repair command.

Create the venv and install `sheetsStatistic/requirements.txt`. From the
`sheetsStatistic` directory run `../deployment/worker/initialize-empty-schema.py`
with this venv as `wbstatistic`, before starting the service. This creates the
current model schema only in an EMPTY database and stamps Alembic HEAD as the
fresh-install baseline. It does not claim historical migrations were executed;
legacy migration scripts are not a complete empty-database bootstrap.
For existing databases, inspect the revision and run reviewed migrations instead.

Upload OAuth files separately, never via a tracked release archive.
`google_token.json` must be owned by `wbstatistic:wbstatistic`, mode 0640;
the OAuth client file and `.env` by `root:wbstatistic`, mode 0640.
Run `configure-google.py TEMPLATE_ID FOLDER_ID` from the app directory with the
venv as the deployment administrator. It validates resource types, trash status
and permissions before writing IDs to `.env`. Reapply `.env` ownership/mode
afterwards because dotenv may replace the file. Restart the worker after changes.

Install `worker-postgresql.conf` into the PostgreSQL cluster's `conf.d` and
restart PostgreSQL. Install `00-wb-key-only.conf` into `/etc/ssh/sshd_config.d`,
validate with `sshd -t`, reload SSH, and verify a second key login.
Install `worker-logrotate.conf` into `/etc/logrotate.d/wbstatistic-worker`;
the two append-output log files must be owned by `wbstatistic:wbstatistic`.

Install and enable the service below, plus the units in `deployment/database-backup`.
Host timezone is Europe/Moscow. The backup timer tries from 06:00 to 10:00 MSK,
skipping after that day's successful backup. The bot host separately pulls one
encrypted copy; see `deployment/database-backup/README.md`. A manual backup was
restored successfully into a separate temporary database during provisioning.

## Role maintenance

Production runs the worker as the unprivileged Linux user `wbstatistic` and
connects to PostgreSQL as the non-superuser role `wbstatistic_app`.

Create or rotate the database role:

```bash
sudo -u postgres psql \
  --dbname=wbstatistic \
  --set=app_role=wbstatistic_app \
  --set=app_password='REPLACE_WITH_A_RANDOM_PASSWORD' \
  --file=deployment/worker/provision-app-role.sql
```

The application directory stays owned by `root:wbstatistic`. Only `logs`,
`.cache`, `tmp`, and `google_token.json` are writable by the worker.

### Public Sheets API and NL notification delivery

Run `deployment/bots/worker-notifications.sql` as PostgreSQL administrator after
creating the scoped bot roles, before updating the client bot and worker. This
additive migration preserves existing data. It gives the client bot only SELECT
and UPDATE access to the worker outbox; it cannot insert arbitrary notifications.
The worker queues messages in PostgreSQL. Only the NL client bot calls Telegram,
polling via the existing SSH database tunnel every minute. Delivery retries are
persistent; sent message bodies are cleared. Delivery is at-least-once: a crash
after Telegram accepted a message but before DB commit can produce a duplicate.

For the current IP-based HTTPS setup, run `enable-sheets-api.py` using the worker
venv as root and restart `wb-sheets-worker`. It includes `sheets-api.nginx.conf`
inside the existing TLS virtual host and configures
`SHEETS_API_BASE_URL=https://77.91.115.226/sheets-api`. Only the listed Apps Script
POST endpoints and health check are exposed; bot/admin routes remain private.
Each copied workbook receives its own signed credential. Existing workbook
configs are not rewritten by this deployment. Sharing remains anyone-with-link
edit access, by product decision. Do not put shared bot/master credentials in a
workbook. Full Google/WB validation is deferred to the first test client.

Install the unit:

```bash
install -o root -g root -m 0644 \
  deployment/worker/wb-sheets-worker.service \
  /etc/systemd/system/wb-sheets-worker.service
systemctl daemon-reload
systemctl restart wb-sheets-worker
systemctl status wb-sheets-worker
```
