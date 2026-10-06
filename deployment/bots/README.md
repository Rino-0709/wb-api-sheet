# Two-bot production host

Confirmed 2026-09-11: `193.109.69.88`, Ubuntu 24.04, hostname `vm-v3-nano`.
The authoritative project is `C:\WbStatisticRnp`, not legacy copies.

## Cabinet deletion wording (2026-10-06)

At 09:36 UTC release `bf4610b` updated only `handlers/sheet.py` in the client
bot. Removed the requested re-creation sentence from the confirmation and the
other-cabinets sentence from the success message, without changing any other
message text or deletion logic. Success now includes a main-menu button using
the existing `back_to_main` callback, which shows the welcome screen. Previously
sent Telegram messages are not rewritten.

Guarded rollout: `deploy_initial_history.py bot --rollout cabinet-copy --release
bf4610b --apply`. Preflight matched `a009f33`; backup:
`/root/wbstatistic-releases/cabinet-copy-bot-bf4610b-20261006T093610Z`.
Only the client bot restarted. Environment, other bots/tunnel PIDs, worker,
web API and PostgreSQL were unchanged. DB/API/getMe checks passed; the bot is
active with no automatic restarts and no new errors in its application log.

Read-only verification of the user's earlier BrandMart deletion:

- Old cabinet `2` and client `4` are absent, including secrets, jobs, progress,
  workbook link, notifications, update logs and daily digest.
- All 15 tables with `spreadsheet_id` have zero rows for the deleted workbook.
- The worker logged Drive deletion at 12:26:41 MSK and the delete endpoint
  returned 200. An independent Drive metadata GET returns 404.
- The other five cabinets remain active with their owner profiles and keys.
- No deletion was repeated, no WB requests were made by this verification,
  and no quotas or production DB records were changed. Fresh onboarding has
  not been exercised by this check.

Tests: bot suite 31 passed (22 subtests), backend suite 329 passed / 3 skipped;
compile and diff checks passed. Tests assert the exact confirmation/success text,
button callback, welcome-screen navigation and rejection of repeated deletion.

## Single-cabinet deletion rollout (2026-10-06)

At 08:25-08:26 UTC release `a009f33` added a per-cabinet delete button with an
explicit named confirmation. Three client-bot files were updated; other bots,
tunnel, configuration and dependencies were untouched. Backup on this host:
`/root/wbstatistic-releases/cabinet-delete-bot-a009f33-20261006T082554Z`.
The companion worker patch is required before restarting this bot.

Client path: My cabinets -> BrandMart (or another chosen shop) -> Delete this
cabinet -> confirmation. Reopen the cabinet card to see the new button: already
sent Telegram keyboards are not rewritten. The warning explains irreversible
workbook/data deletion and preservation of the other cabinets and owner profile.
The existing delete-all menu item remains separate. Stale/wrong-ID confirmations
are rejected; unconfirmed backend responses do not display success.

No actual cabinet was deleted during deployment. User-operated deletion and fresh
BrandMart onboarding are still the next end-to-end test. DB/API/getMe and startup
checks passed. Tests exercised owner isolation, confirmation, errors/retries,
task cancellation and fresh 90-day re-creation with fake external services.
Full rollout/rollback notes: [worker runbook](../worker/README.md#empty-ads-and-single-cabinet-deletion-2026-10-06).

## Initial-load link delivery rollout (2026-10-06)

Spreadsheet client bot `@PrimeSeller_wb_bot` now runs the five affected source
files from `8cbe488`. Only `wb-client-bot.service` was stopped/restarted. Admin
bot, separate website bot and SSH tunnel retained their PIDs and configuration.
Backup: `/root/wbstatistic-releases/initial-history-bot-8cbe488-20261006T074939Z`.
The worker was updated and health-checked before polling was resumed at 07:50 UTC.

The bot no longer promises a link after eight hours. It checks backend readiness
before sending any pending cabinet notification, including legacy timer rows.
The ready notification tells the user to activate the copied workbook through
`Prime seller -> Включить таблицу`. An unavailable backend does not release a link.
This does not make Telegram delivery exactly-once across a send/commit crash.

Read-only DB access, authenticated worker access, Telegram getMe, polling startup
and the delayed-notification loop were checked. No synthetic customer was added
and no test message/link was sent. Full delivery must be checked using a genuinely
new WB seller; another Telegram account or another token for an existing seller
must not bypass duplicate-cabinet protection. Paid checkout is not exercised by
the currently configured free-RNP bot mode.

Rollout/rollback details: [worker runbook](../worker/README.md#initial-90-day-history-rollout-2026-10-06).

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

## Access isolation (2026-09-11)

- RU SSH additionally uses `20-tunnel-restrictions.conf`: local TCP forwarding
  to the two approved ports only; no reverse/socket forwarding or SSH sessions.
- `wb-tunnel-firewall.service` on NL atomically configures a separate iptables
  chain. Only `wbclient`, `wbadmin` and root may connect to 15432/18000. The tunnel
  requires this service before startup. UFW reload preservation was tested.
- Each bot has a separate non-owner PostgreSQL role, `wb_bot_client` and
  `wb_bot_admin`, limited to explicit runtime tables. Neither can create schema
  objects/temp tables, manage roles, replicate or read the analytics tables.
  Worker migrations must create new tables and explicitly grant required rights
  before bot upgrades; bot startup is not a privileged migration mechanism.
- Worker `CLIENT_BOT_API_KEY` and `ADMIN_BOT_API_KEY` are distinct. Client keys
  cannot access `/api/v1/admin/*`; the master sheet-signing key is not accepted
  for bot API authentication when scoped credentials are configured.
- Local root recovery directory also contains `bot-scoped-access.json` with the
  current bot credentials. Earlier `bots-provision.json` is only the initial
  bootstrap artifact: reapply scoped credentials before starting restored bots.

Provision existing installations with `provision-scoped-access.py` on RU, then
pass its root-only `/root/wb-bot-scoped-access.json` to `apply-scoped-access.py`
on NL over SSH. Save it locally outside Git. Apply the matching backend code
and restart both bots and worker together. Never rotate the sheet-signing key
as part of this process, since copied sheets depend on it.
`verify-isolation.py` checks live DB/API restrictions as each bot UID.

Operational admin SSH remains key-only but is not IP-allowlisted to avoid
locking out a changing home IP. Root/provider access is still trusted. A stolen
bot process or its credentials can access the runtime records/API operations
granted to that bot; this is not per-client row-level isolation or a guarantee
against disclosure. Admin Telegram access still supports username allowlisting;
prefer confirmed numeric Telegram IDs in a separate reviewed change.

Reference semantics: [OpenSSH Match/forwarding](https://man.openbsd.org/sshd_config)
and [PostgreSQL grants](https://www.postgresql.org/docs/16/sql-grant.html).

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
