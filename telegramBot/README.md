# WB Statistic — Telegram Bot

Telegram bot for Wildberries sellers.
Automatically pulls statistics via the WB API, formats them in a Google Sheet, and delivers AI-powered recommendations.

---

## Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.11+ |
| PostgreSQL | 14+ |
| YooKassa account | — |

---

## Quick Start (local development / polling mode)

### 1. Clone the repo and enter the folder

```bash
cd telegramBot
```

### 2. Create a virtual environment

```bash
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows
.venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

```bash
cp .env.example .env
```

Open `.env` and fill in **all** required values:

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Your Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `SUPPORT_USERNAME` | Telegram username of the support account (no `@`) |
| `DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD` | PostgreSQL connection details |
| `YOOKASSA_SHOP_ID` | Your YooKassa shop ID |
| `YOOKASSA_SECRET_KEY` | Your YooKassa secret key |
| `FERNET_KEY` | Encryption key (generate once, see below) |
| `BACKEND_URL` | URL of the sheetsStatistic backend service |
| `BACKEND_API_KEY` | Shared secret for bot ↔ backend authentication |

**Generate a Fernet key:**

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy the output into `FERNET_KEY` in your `.env`.
⚠️ **Keep this key safe.** If lost, you cannot decrypt stored WB API keys.

### 5. Create the database

```bash
# Start PostgreSQL, then:
psql -U postgres -c "CREATE DATABASE wbstatistic;"
```

Tables are created automatically on bot startup (via SQLAlchemy `create_all`).

### 6. Run the bot (polling mode)

```bash
python main.py
```

Leave `WEBHOOK_HOST` empty in `.env` to use polling — ideal for local testing.

---

## Production Setup (webhook mode)

### 1. Deploy to a server with HTTPS

The server must have a valid SSL certificate (Let's Encrypt works fine).

### 2. Set `WEBHOOK_HOST` in `.env`

```
WEBHOOK_HOST=https://yourdomain.com
WEBHOOK_PATH=/webhook/telegram
WEBHOOK_PORT=8080
```

### 3. Configure YooKassa webhooks

In your YooKassa merchant dashboard, add a webhook URL:

```
https://yourdomain.com/webhook/yookassa
```

Select the `payment.succeeded` event.

### 4. Run the bot

```bash
python main.py
```

The bot will:
1. Register the Telegram webhook automatically.
2. Start an `aiohttp` web server on `WEBHOOK_PORT`.
3. Handle both Telegram updates and YooKassa payment notifications.

---

## Database Migrations (Alembic)

```bash
# Initialise (first time only)
alembic init alembic

# Create a migration after model changes
alembic revision --autogenerate -m "describe change"

# Apply migrations
alembic upgrade head
```

> For MVP you can skip Alembic and rely on `create_all` at startup.
> Switch to Alembic before going to production.

---

## Project Structure

```
telegramBot/
├── main.py                   # Bot entry point, dispatcher, webhook server
├── config.py                 # pydantic-settings configuration
├── requirements.txt
├── .env.example
│
├── handlers/
│   ├── start.py              # /start, main menu
│   ├── payment.py            # Subscription flow, YooKassa payments
│   ├── key_input.py          # WB API key collection (FSM)
│   ├── sheet.py              # /my_sheet command
│   ├── support.py            # Support button
│   └── common.py             # Fallback + global error handler
│
├── keyboards/
│   ├── inline.py             # All inline keyboards
│   └── reply.py              # Reply keyboards (cancel button)
│
├── database/
│   ├── models.py             # SQLAlchemy ORM models
│   ├── engine.py             # Async engine + create_tables()
│   └── session.py            # Async session factory
│
├── services/
│   ├── yookassa_service.py   # YooKassa SDK wrapper (async)
│   └── backend_service.py    # HTTP client for sheetsStatistic
│
├── middleware/
│   ├── logging.py            # Logs every incoming update
│   ├── rate_limit.py         # Per-user rate limiter
│   └── subscription.py       # Injects subscription status into handlers
│
└── utils/
    ├── encryption.py         # Fernet encrypt/decrypt for WB API keys
    └── validators.py         # WB API key format validation
```

---

## Security Notes

- WB API keys are **never logged** and are stored **only encrypted** (Fernet AES-128-CBC + HMAC).
- Payment data (card numbers, etc.) is handled entirely by YooKassa — we only store payment IDs.
- All secrets are loaded from environment variables — never hardcoded.
- The bot requests **Statistics-only** (read-only) API keys from users.

---

## Next Steps

1. Integrate with `sheetsStatistic` backend service.
2. Implement automatic subscription renewal (cron job calling `YooKassaService.create_recurrent_payment`).
3. Add Alembic migrations.
4. Add admin panel / broadcast functionality.
5. Move rate-limit storage to Redis for multi-instance deployments.
