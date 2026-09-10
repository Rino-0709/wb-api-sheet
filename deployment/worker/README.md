# Worker service account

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

Install the unit:

```bash
install -o root -g root -m 0644 \
  deployment/worker/wb-sheets-worker.service \
  /etc/systemd/system/wb-sheets-worker.service
systemctl daemon-reload
systemctl restart wb-sheets-worker
systemctl status wb-sheets-worker
```
