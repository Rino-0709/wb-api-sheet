-- Run in the worker database as its owner/superuser before deploying the admin bot.
-- Column-level access intentionally excludes wb_api_key_encrypted and seller_sid.
GRANT SELECT (id, telegram_id, client_id, cabinet_name, spreadsheet_id, is_active, created_at)
ON TABLE public.user_sheets TO wb_bot_admin;
