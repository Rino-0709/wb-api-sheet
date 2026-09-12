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
