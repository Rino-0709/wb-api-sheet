# Account and cabinet commands

`/clients` counts Telegram accounts in `users`, including accounts without a
cabinet. Each account's cabinet count comes from `user_sheets.telegram_id`.
`/cabinets` lists worker-owned cabinets with owner, client sync status and sheet.
The enabled count refers to `user_sheets.is_active`, not sync completion.
Both commands show at most 15 recent entries; cabinet messages are chunked.
`/export_clients` exports one CSV row per Telegram account and its cabinet count.

Deployment requires the restricted grant in `tools/grant-admin-cabinet-read.sql`.
No database migration or changes to cabinet/job identity are required.

Run `python -m unittest discover -s tests -v` from `adminTelegramBot` with test
BOT_TOKEN and FERNET_KEY environment variables (no database connection needed).

## Operational regression checks

`test_admin_flows.py` covers access control, invalid command arguments, cabinet
selection, pending creation, subscription identity, stale/active Retry, network
failures, HTML pagination, CSV formula escaping, summary routing, snooze and
monitor recovery. Destructive actions and subscription writes use mocks.

`python tests/smoke_readonly.py` explicitly runs read-only commands against the
configured database and health endpoints. Telegram replies are intercepted;
it never starts polling, sends messages, creates sheets or changes subscriptions.

`/trigger <telegram_id> [client_id]` selects a cabinet using the `client_id`
displayed by `/cabinets`. The failed-job button starts a NEW cabinet update;
it does not replay the original job type/date range. Active jobs block this button.
After an API timeout, inspect `/active` and `/cabinets` before retrying, since
the worker may have accepted the original request.

During a DB outage the monitor logs locally and retries rather than attempting
to store an alert in the unavailable database. Recovery emits a DB recovery event.
Immediate DB-outage alerts require the independent infrastructure monitoring.

Service-down alerts require three consecutive failed checks per monitored name.
A successful check resets the counter; recovery is reported only after a confirmed
down event. Counters reset when the bot restarts. HTTP errors include their type.
