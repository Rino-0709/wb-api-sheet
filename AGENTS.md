# Repository Working Rules

## Authoritative workspace

- `C:\WbStatisticRnp` is the only authoritative local copy of this project.
- Do not copy code from similarly named legacy folders unless the user explicitly
  requests a reviewed migration.
- Preserve existing user changes and inspect `git status` before editing.
- After each completed change, run relevant checks, commit, and push to GitHub.
  The user has authorized this workflow; do not request confirmation each time.
- The shortened version does not account for tax in RNP profit calculations.
- Product costs come only from 'Мои товары' column O, without effective dates.
  Average all sizes with a filled cost, including zero; ignore blank costs.
  Do not read legacy cost history or recreate history columns Q:AX.

## Infrastructure status

- The user-confirmed DB/worker server is `77.91.115.226` (Ubuntu 24.04,
  OS hostname `31562.example.ru`), provisioned on 2026-09-11.
- Only PostgreSQL and the shortened worker run there. The two Sheets bots run on the
  user-confirmed `193.109.69.88` (Ubuntu 24.04, hostname `vm-v3-nano`).
- The separate website bot `@prime_seller_web_bot` also runs on the bot host since
  2026-10-01: `primeseller-web-client-bot.service`, user `pswebbot`, its own
  `/opt/primeseller-web-bot` and `/etc/primeseller-web-bot`. Private backend is
  disabled; menu/help/support only. See `deployment/web-bot/README.md` for migration.
- Bot-host SSH key: `~/.ssh/wb_rnp_bots_2026`; production units and setup are
  documented in `deployment/bots/README.md`. Do not start duplicate local polling.
- Use the dedicated SSH key at `~/.ssh/wb_rnp_prod_2026`. Password SSH is disabled.
- PostgreSQL and worker API listen on loopback only. The bot host has a restricted
  persistent SSH tunnel. Apps Script uses `https://api.primeseller.ru/sheets-api`;
  the old IP-based HTTPS URL remains available for cached workbook configuration.
- Local recovery files are in `C:\Users\spehl\WBStatistic-Access`, outside Git.
- The bot host retains one encrypted DB backup; its decryption key is not there.
- Bots use separate non-owner DB roles and scoped API keys. See the access
  isolation section in `deployment/bots/README.md`; do not restore shared worker
  DB credentials or the sheet-signing key into bot configuration.
- Grafana runs on RU behind HTTPS at `https://77.91.115.226/`. Only monitoring and
  allowlisted workbook API routes are public; bot/admin API routes remain private.
  See `deployment/worker/DOMAIN.md` for domain setup and `monitoring/README.md` for IP certificate
  renewal, restricted bot metrics SSH and root-only local recovery credentials.
- Other IP addresses and credentials found in historical files are obsolete and must
  not be used for SSH, deployment, database access, or service configuration.
- Before any remote action, obtain the new target from the user and verify its
  identity with a read-only check.

## Secrets

- Never commit `.env`, OAuth tokens, service-account files, database dumps, or
  deployment credentials.
- Build new server configuration from `.env.example`; do not upload an old local
  `.env` as production configuration.
- Rotate credentials before the next production launch when practical.

## Google Sheets

- Template IDs and Drive locations from historical notes must be revalidated
  before creating new client spreadsheets.
- Keep Apps Script source in `sheetsStatistic/google_apps_script` and backend
  template assets in `sheetsStatistic/templates` under version control.

## Verification

- Track database migrations in `sheetsStatistic/alembic/versions`.
- Run the backend test suite and compile checks before deployment.
- Deployment archives must exclude local environments, caches, logs, secrets,
  temporary snapshots, and AI-agent settings.
