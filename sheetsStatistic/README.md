# sheetsStatistic — WB Statistic Backend Service

FastAPI service that:
1. Fetches Wildberries statistics via official WB APIs
2. Writes data into individual Google Sheets for each seller
3. Schedules daily updates (staggered by user_id)
4. Notifies sellers via Telegram after each update

---

## Architecture

```
telegramBot (aiogram)       sheetsStatistic (FastAPI)
──────────────────────       ─────────────────────────
User pays & sends key   ──► POST /api/v1/sheets/create
                             │  → copy master template
                             │  → write fresh WB data
                             └► return sheet_url

Scheduler (APScheduler):
  Every 24h per user:  run_update_for_user(telegram_id)
  → Fetch WB APIs → Write sheet → Notify via Telegram
```

## Supported workbook

This shortened version uses the following tabs, defined in
`services/sheets/client_template.py`:

1. РНП по кабинету
2. РНП по SKU
3. РНП по склейке
4. Внешняя реклама и самовыкупы
5. Мои товары
6. Дата
7. Планирование
8. План/Факт
9. __service_config (service configuration)
10. _Технический (helper data)

Wildberries data is collected into PostgreSQL. Reports are rebuilt from stored
metrics and manual inputs. RNP profit and ROI calculations do not deduct tax
in this version.

## Current product costs

Enter current unit costs directly in `Мои товары!O4:O`, without dates.
The same current cost applies to every report day, including past periods.
Article costs are the arithmetic mean across all sizes (including inactive
sizes): zero is a valid cost; blank cells are excluded from the average.
If all sizes are blank, the cost remains unspecified. Editing or clearing O
refreshes RNP, Planning and Plan/Fact from stored data, without refetching WB.

History columns Q:AX and the `/save-cost-history` endpoint are no longer used.
The legacy database table and migrations are retained, but not read or written.

Before using the new template, upload `google_apps_script/manual_storage_sync.gs`
and run `prepareMyProductsCurrentCosts` once in Apps Script. It freezes existing
O formulas as values before deleting recognized Q:AX history columns, preserving
helper columns to their right. Do not manually delete history before this step.
The function is safe to run again after conversion. A customized or expanded
history layout must be reviewed separately. Clear example costs in the template
if needed, and install workbook triggers using the sheet menu.

## Setup

### 1. Install dependencies

```bash
cd sheetsStatistic
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
```

Fill in `.env`:
| Variable | Description |
|---|---|
| `DB_*` | PostgreSQL (same DB as telegramBot) |
| `FERNET_KEY` | **Must match** telegramBot's FERNET_KEY |
| `BOT_TOKEN` | Same Telegram bot token |
| `API_KEY` | Shared secret between bot and this service |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Path to service account JSON |
| `MASTER_TEMPLATE_SPREADSHEET_ID` | Set after step 4 |

### 3. Set up Google Cloud

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a project → Enable **Google Sheets API** + **Google Drive API**
3. Create a **Service Account** → download JSON key
4. Save as `google_service_account.json` in this folder
5. Copy the service account email (e.g. `wb@myproject.iam.gserviceaccount.com`)

### 4. Create the master template (once)

```bash
python -m scripts.create_master_template
```

Copy the printed `Spreadsheet ID` into `.env`:
```
MASTER_TEMPLATE_SPREADSHEET_ID=your_master_template_spreadsheet_id
```

### 5. Run database migrations

The `telegramBot` already created the `users`, `subscriptions`, `payments` tables.
This service adds `user_sheets` and `update_log`:

```bash
# Option A: Auto-create (on startup, no migration history)
python main.py    # creates tables automatically

# Option B: Alembic (recommended for production)
alembic revision --autogenerate -m "add user_sheets and update_log"
alembic upgrade head
```

### 6. Start the service

```bash
python main.py
# or
uvicorn main:app --host 0.0.0.0 --port 8000
```

---

## Wildberries API Endpoints Used

| Sheet | WB API Endpoint | Base URL |
|---|---|---|
| `Воронка продаж` | `POST /api/v1/nm-report/detail` | seller-analytics-api.wildberries.ru |
| `Продажи` | `GET /api/v1/supplier/sales` | statistics-api.wildberries.ru |
| `РК Стата` | `POST /adv/v2/fullstats` | advert-api.wildberries.ru |
| `РК Зоны показов` | `GET /adv/v2/auto/stat` | advert-api.wildberries.ru |
| `ТурбоМинимум` | Same as Зоны (placementType 1/2/3) | advert-api.wildberries.ru |

**Required WB API token permissions:**
- Statistics (Статистика) — read-only ✓
- Analytics (Аналитика) — read-only ✓
- Advertising (Реклама) — read-only ✓

---

## Scheduling Logic

Each user's update time = `00:00 UTC + (telegram_id % 1440) minutes`

This spreads users evenly across 24 hours:
- User with telegram_id=5000001 → offset=1 min → 00:01 UTC
- User with telegram_id=5001000 → offset=1000 min → 16:40 UTC
- User with telegram_id=5001441 → offset=1 min → 00:01 UTC (same as first, sequential)

---

## API Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | Health check |
| `POST` | `/api/v1/sheets/create` | X-API-Key | Create sheet for new user |
| `GET` | `/api/v1/sheets/status/{id}` | X-API-Key | Get sheet status |
| `GET` | `/api/v1/sheets/operator-status/{id}` | X-API-Key | Extended onboarding/backfill diagnostics |
| `POST` | `/api/v1/sheets/trigger-update` | X-API-Key | Manual update trigger |

Interactive docs (debug mode): http://localhost:8000/docs

---

## Project Structure

```
sheetsStatistic/
├── main.py                          # FastAPI app, startup, scheduler
├── config.py                        # pydantic-settings
├── requirements.txt
├── alembic.ini
│
├── api/
│   ├── deps.py                      # X-API-Key auth
│   └── endpoints/
│       ├── health.py
│       └── sheets.py                # create, status, trigger-update
│
├── database/
│   ├── models.py                    # UserSheet, UpdateLog
│   ├── engine.py
│   └── session.py
│
├── services/
│   ├── wildberries/
│   │   ├── client.py                # Async WB HTTP client (retry/backoff)
│   │   ├── funnel.py                # Воронка продаж fetcher
│   │   ├── sales.py                 # Продажи fetcher
│   │   ├── advertising.py           # РК Стата + Зоны fetcher
│   │   └── schemas.py               # Pydantic models for WB responses
│   │
│   ├── sheets/
│   │   ├── auth.py                  # Google service account auth
│   │   ├── template_builder.py      # Build all 21 sheets + formulas
│   │   ├── writer.py                # Write raw data to sheet ranges
│   │   └── drive.py                 # Drive: copy, share
│   │
│   ├── ai/
│   │   └── gigachat_service.py      # PLACEHOLDER (not implemented yet)
│   │
│   ├── scheduler.py                 # APScheduler setup
│   └── telegram_notifier.py         # Send daily notifications
│
├── tasks/
│   └── update_job.py                # Per-user update job
│
├── scripts/
│   └── create_master_template.py    # Run once to build template
│
└── utils/
    ├── encryption.py                # Fernet (same key as telegramBot)
    └── date_utils.py
```

---

## GigaChat AI (Future)

The `services/ai/gigachat_service.py` file is a stub.
When GigaChat is integrated it will:
- Analyse DRR, CTR, CPM trends
- Suggest pricing changes based on SPP dynamics
- Recommend stock replenishment
- Write recommendations to a new "AI Аналитика" sheet tab
- Include a brief AI summary in the daily Telegram notification
