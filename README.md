# HealthPilot

Personal health coach: Telegram bot + FastAPI backend with Gemini meal-photo analysis,
Apple Health sync, weight trends, and timezone-aware end-of-day summaries.

## Run locally

1. `python -m venv .venv && source .venv/bin/activate` (Windows: `.venv\Scripts\activate`)
2. `pip install -r requirements.txt`
3. `cp .env.example .env` and fill in `TELEGRAM_BOT_TOKEN` (from @BotFather), `GEMINI_API_KEY`,
   `HEALTHPILOT_INGEST_KEY` (any secret string), optionally `DATABASE_URL`
   and `ALLOWED_TELEGRAM_CHAT_IDS`.
4. `uvicorn app.main:app --reload` — the Telegram long-polling loop and the EOD scheduler
   start automatically when a real `TELEGRAM_BOT_TOKEN` is set.
5. Tests (offline): `pytest`
6. Docker: `docker compose up --build`

> **Security:** an empty `ALLOWED_TELEGRAM_CHAT_IDS` lets anyone use the bot. Set it in production.

## Bot commands

`/start`, `/weight <kg>`, `/timezone <IANA name>`, `/summary`, `/trends`, or send a meal photo.

## iPhone Apple Health Shortcut

1. Open **Shortcuts** > **+** > new shortcut "HealthPilot Sync".
2. Add **Find Health Samples** (Steps, start date is today, Group by Day) and a second one for
   **Active Energy**; use **Calculate Statistics** (Sum) on each.
3. Add **Get Contents of URL**: URL `https://<your-host>/api/v1/apple-health/ingest`,
   Method `POST`, Header `X-API-Key: <HEALTHPILOT_INGEST_KEY>`, Request Body JSON:
   `local_date` (Current Date formatted `yyyy-MM-dd`), `steps`, `active_energy_kcal`,
   `phone_timezone` (e.g. `Asia/Singapore`).
4. In **Automation**, run it daily (e.g. 21:00) with "Run Immediately".

## Deploy on Render

1. Push the repo to GitHub.
2. Render: **New > Web Service**, select the repo, Runtime **Docker**.
3. Add environment variables from `.env.example` (use a Supabase/Render Postgres URL
   for `DATABASE_URL`; `postgresql://` is auto-converted to asyncpg).
4. Deploy; use the service URL in the iPhone Shortcut. Health check path: `/api/v1/health`.
   Use a plan that does not sleep, so the bot's polling and scheduler keep running.
