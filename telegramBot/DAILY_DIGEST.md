# Daily cabinet digest

- Enabled by default for each active cabinet after its sheet link is available.
- Starts at 10:00 Europe/Moscow (UTC+3), polled every 30 seconds. Delivery takes
  time for many cabinets; 10:00 is the start, not an exact simultaneous deadline.
  On first deployment existing cabinets start at the next 10:00, not immediately.
- Reports yesterday using cached `funnel_daily`, never extra WB/Sheets requests.
- Shows orders/count/value and weighted cart-to-order conversion, without buyouts
  or a disclaimer footer. The attention section is omitted when there are no alerts.
- Up to three SKU alerts versus seven complete preceding days per SKU:
  conversion down >=25% relatively and >=2 percentage points, with >=20 carts
  yesterday, >=140 carts and >=14 orders in the baseline; otherwise orders down
  >=50% with baseline average >=5/day. No alerts from partial history. Seasonality
  is not adjusted; suggestions are checks, not assertions of causality.
- Missing yesterday produces a clear unavailable-data message, not zero sales.
  It counts as that day's report; no second report when WB data arrives later.
- Cabinet menu and each digest offer explicit disable/enable actions. Settings
  apply to one owned cabinet, persist in PostgreSQL, and survive restart.
- `cabinet_daily_digest` records last delivered report date and retry time. Polling
  derives pending work again after restart and catches up the current day's report
  until midnight Moscow, without sending a backlog of old reports. Re-enabling
  after 10:00 sends today's report if not already delivered.
- Delivery holds the same per-owner advisory lock as deletion plus a row lock.
  Normal duplicate polls are suppressed. Telegram send and PostgreSQL commit
  cannot be atomic: a crash between them can cause one duplicate on retry.
- Telegram flood limits use retry_after; other failures retry in ten minutes.
  TelegramForbiddenError disables that cabinet's digest until manually re-enabled.
- Apply backend Alembic migration 20260917_01 BEFORE restarting either service.
  Migration grants the existing wb_bot_client role SELECT/INSERT/UPDATE on the
  new state table only; no bot read access to analytics tables is required.
  The backend endpoints accept only the client-bot key (legacy fallback only
  when both scoped bot keys are unset). Owner/cabinet access is rechecked.

Tests: backend `python -m pytest tests/test_daily_digest.py`; client app
`python -m unittest discover -s tests` (run from the respective app directories).
