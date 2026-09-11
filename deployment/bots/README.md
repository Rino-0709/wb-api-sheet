# Two-bot production host

Confirmed 2026-09-11: `193.109.69.88`, Ubuntu 24.04, hostname `vm-v3-nano`.
The authoritative project is `C:\WbStatisticRnp`, not legacy copies.

## Services

- `wb-client-bot`: free RNP client bot, `/opt/wbstatistic/telegramBot`, user `wbclient`.
- `wb-admin-bot`: `/opt/wbstatistic/adminTelegramBot`, user `wbadmin`.
- `wb-telegram-bot` is a client service alias required by the admin health check.
- `wb-worker-tunnel`: unprivileged `wbtunnel`, automatic reconnect.
- `wb-offsite-backup.timer`: one encrypted copy of the worker database.

Current client Telegram identity: `@PrimeSeller_wb_bot` (switched 2026-09-11).
The former `@auth_hackathon_bot` polling instance is stopped. Admin identity
remains `@wb_sheets_admin_bot`. Existing database records were not changed.
Users must start the new bot before it can message them.

Both bots use long polling; no public webhook or database ports are opened.
Root passwords were rotated; password SSH is disabled and fail2ban is enabled.
Use `~/.ssh/wb_rnp_bots_2026` for administration.
The worker remains `77.91.115.226`, using `~/.ssh/wb_rnp_prod_2026`.

The tunnel exposes worker loopback ports on the bot host only:

| Bot host address | Worker destination |
| --- | --- |
| 127.0.0.1:15432 | 127.0.0.1:5432 |
| 127.0.0.1:18000 | 127.0.0.1:8000 |

Transport is SSH encrypted. DB SSL is disabled only inside this tunnel.
Its separate SSH key is in `/etc/wbstatistic/tunnel_key`, readable only by
`wbtunnel` and root. The pinned host key is in `/etc/wbstatistic/known_hosts`.
On the worker, the authorized key is restricted to the bot source IP and these
two destination ports, with no interactive shell or arbitrary command access.

## Deployment

Release archives contain tracked `telegramBot` and `adminTelegramBot` only,
without `.env`, caches, logs or local environments. Install separate Python
venvs and each bot's `requirements.txt`. Keep source files root-owned.

`prepare-secrets.py` runs locally and validates current bot tokens and absence
of webhooks. It selects ONLY bot identities/admin settings from local `.env`;
server passwords/API/Fernet settings come from the new worker recovery file.
Output must be a private directory outside Git. Never upload historical `.env`.

On a FRESH host, pass that JSON on stdin to `bootstrap-bots.py`. First verify
an independent SSH key login. The script creates service users, new `.env`
files and rotates root's password. It refuses existing bot configuration.
Install the systemd units, restricted tunnel access and pinned host key, verify
the tunnel, then start the client bot before the admin bot to initialize tables.
`configure-worker-notifications.py` sets the worker's client bot token from stdin.

Run `verify-bot.py` with each bot's venv from its working directory to check
database, authenticated backend access and Telegram identity without sending
messages or creating client spreadsheets. Check journals for polling conflicts.
Do not run another polling instance with the same tokens locally.

For token changes, `switch-client-token.py --expected USERNAME` reads stdin and
checks Telegram identity and absence of a webhook. Apply with `--env PATH` and
`--group SERVICE_GROUP` on Linux after stopping the old client service. Update
both client and worker tokens before restarting; do not change admin credentials.
`--recovery-json PATH` updates the protected local provisioning artifact.
If the worker cannot reach Telegram, validate on the bot host/local PC and use
`configure-worker-notifications.py` to apply the validated token on the worker.
During this switch the RU worker's direct Telegram connection timed out, while
NL bot checks succeeded. Direct worker notifications need a separate connectivity
fix; changing a token does not repair that network path.

## Recovery and readiness

Local protected recovery directory: `C:\Users\spehl\WBStatistic-Access`.
It contains the new root passwords and backup decryption key, outside Git.
Keep an additional secure copy separately from this PC. Passwords are usable
via provider console, not password SSH. Never paste these files into logs/chat.

Public HTTPS and a full client-table end-to-end test are still pending.
The bots can run without a domain, but Apps Script cannot call the SSH tunnel.
