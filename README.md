# 🥗 HealthPilot — AI-Powered Personal Health & Nutrition Coach

**HealthPilot** is an open-source, 24/7 cloud-hosted **AI Personal Health & Nutrition Coach** built with **Python (FastAPI)**, **Supabase PostgreSQL**, **Google Gemini / Gemma Vision**, **Telegram Bot API**, **iOS Apple Health Shortcuts**, and **Matplotlib**.

It runs **100% in the cloud for $0/month**—meaning you can close your laptop and track your meals, weight, daily steps, calorie deficit, and weight-loss trends anytime from **Telegram on your phone**.

---

## ✨ Key Features

* 📸 **AI Meal Photo Logging (Gemini & Gemma Vision Cascade):** Snap a photo of any meal (from local Malaysian/Singaporean hawker dishes like *Chicken Rice, Laksa, Nasi Lemak, Char Kway Teow, Yong Tau Foo, Sliced Fish Soup* to Western meals). HealthPilot automatically identifies the dish, estimates portion size, and logs **Calories, Protein, Carbs, and Fat** with instant coaching feedback.
* 💬 **Natural Language Conversational Coach:** Talk to your bot in plain English without memorizing slash commands—ask *"What should I eat for dinner tonight?"*, *"Tell me my current weight"*, *"I ate 2 boiled eggs and kopi"*, or *"My weight is 65.5kg"*.
* 🍎 **Automated iPhone Apple Health Sync (100% Free via iOS Shortcuts):** Automatically syncs your daily **Steps**, **Active Energy Burned (kcal)**, **Weight**, and **Current Phone Timezone** to your cloud database every evening—no paid third-party app required.
* 🌍 **Dynamic Timezone-Aware Nightly Summaries:** Automatically detects when you travel to a new timezone and sends your **End-of-Day Nutrition Summary**, **Next-Day Meal Recommendations**, and **Weight Trend Chart** at your local bedtime (default `21:30`).
* 📈 **In-Memory Matplotlib Trend Charts:** Generates crisp PNG charts of your daily weight, **7-day moving average**, and **goal trajectory line** in memory (`io.BytesIO` — zero disk bloat) and sends them directly to your Telegram chat.
* 🛡️ **Self-Diagnosing AI Engine & Offline Fallback:** Automatically cascades across multiple Google AI Studio models (`gemini-3.1-flash-lite-preview`, `gemma-4-31b-it`, `gemini-3-flash-preview`, `gemini-2.5-flash`, `gemini-2.0-flash`), retries `HTTP 400` JSON-mode restrictions automatically, and includes a built-in `/ai_status` live diagnostics tool.

---

## 📱 What Can You Do With HealthPilot? (Commands & Chat Guide)

### 1. Telegram Slash Commands

| Command | Example | What It Does |
|:---|:---|:---|
| `/start` | `/start` | Links your Telegram account, greets you, and shows your current weight, goal weight, daily calorie/protein targets, and active timezone. |
| `/weight` | `/weight` | Shows your full **Weight Status Card**: Current weight, Start weight, Goal weight, kg left to go, **7-day moving average**, and your last 5 weigh-ins. |
| `/weight <kg>` | `/weight 65.4` | Logs a new weight entry (in kg) and replies with your updated progress and 7-day moving average. |
| `/meals` | `/meals` | Lists all meals you logged today (numbered `1, 2, ...` with calories & macros) plus your total intake vs. daily target. |
| `/undo` | `/undo` | Deletes the most recently logged meal from today and recalculates your remaining calorie budget. |
| `/summary` | `/summary` | Generates and displays today's complete **Daily Coaching Summary** (calories, macros, steps, active burn, weight) + **Tomorrow's Game Plan**. |
| `/trends` | `/trends` | Generates and sends your **Weight Trend vs. Goal PNG Chart** directly into Telegram. |
| `/timezone <tz>` | `/timezone Asia/Singapore` | Manually updates your IANA timezone (also updates automatically whenever your iPhone Apple Health Shortcut syncs!). |
| `/ai_status` | `/ai_status` | Runs a live diagnostic check on your Google Gemini/Gemma API key, lists available models, and reports the active working model. |
| `/help` | `/help` | Displays the quick help menu of available commands and chat examples. |

### 2. Natural Language Chat Examples (No `/` Slash Needed!)

You can also message the bot naturally just like texting a human coach:
* **Log a meal by photo:** Send any food photo (optionally add a caption like `"chicken rice, half rice"` for even higher accuracy).
* **Log a meal by text:**
  * `"I ate chicken rice"`
  * `"Breakfast: 2 soft boiled eggs and kopi"`
  * `"I had sliced fish soup for lunch"`
* **Log your weight by text:**
  * `"My weight is 65.5kg"`
* **Ask your coach questions:**
  * `"Tell me my current weight"`
  * `"What should I eat for dinner tonight?"` *(Uses your actual remaining calories & protein gap today to suggest realistic meals!)*
  * `"How am I doing today?"`

> **🔒 Security Note:** In production, always set `ALLOWED_TELEGRAM_CHAT_IDS` to your personal numeric Telegram ID. Leaving `ALLOWED_TELEGRAM_CHAT_IDS` empty allows anyone who discovers your bot username to message it.

---

## 🚀 Zero-Coding Setup Guide (Deploy Your Own for $0/Month in 15 Minutes!)

Even if you have **zero programming experience**, you can deploy your own personal HealthPilot in the cloud for **100% free** by following these 6 steps.

---

### Step 1: Create Your Free Cloud Database on Supabase (5 mins)

1. Go to [https://supabase.com/dashboard](https://supabase.com/dashboard) and sign up for a free account.
2. Click **New Project**:
   * **Name:** `HealthPilot`
   * **Database Password:** Create a strong password using **only letters and numbers** (e.g. `HealthPilot2026Pass` — avoid symbols like `@`, `#`, or `/` so connection URLs never break!) and **save it in Notepad**.
   * **Region:** Choose the region closest to you (e.g., `Southeast Asia (Singapore)`).
3. Once your project finishes setting up (~1 minute), click **SQL Editor** on the left sidebar -> click **New query**.
4. Copy and paste the entire SQL block below into the SQL Editor and click **Run** (bottom right):

<details>
<summary>📋 <b>Click here to expand and copy the full Supabase SQL Setup Script</b></summary>

```sql
-- ============================================================================
-- HEALTHPILOT POSTGRESQL SCHEMA (FOR SUPABASE)
-- ============================================================================

-- 1. USERS TABLE
CREATE TABLE IF NOT EXISTS public.users (
    id SERIAL PRIMARY KEY,
    telegram_chat_id BIGINT UNIQUE,
    name VARCHAR(120) NOT NULL DEFAULT 'Low Qian Tong',
    height_cm DOUBLE PRECISION NOT NULL DEFAULT 162.0,
    start_weight_kg DOUBLE PRECISION NOT NULL DEFAULT 66.0,
    current_weight_kg DOUBLE PRECISION NOT NULL DEFAULT 66.0,
    goal_weight_kg DOUBLE PRECISION NOT NULL DEFAULT 55.0,
    daily_calorie_target INTEGER NOT NULL DEFAULT 1400,
    daily_protein_target_g INTEGER NOT NULL DEFAULT 90,
    timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Singapore',
    eod_summary_time VARCHAR(5) NOT NULL DEFAULT '21:30',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. MEAL LOGS TABLE
CREATE TABLE IF NOT EXISTS public.meal_logs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    logged_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    local_date DATE NOT NULL,
    meal_type VARCHAR(32) NOT NULL DEFAULT 'snack',
    description TEXT,
    calories INTEGER NOT NULL DEFAULT 0,
    protein_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    carbs_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    fat_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    confidence_score DOUBLE PRECISION,
    ai_feedback TEXT
);
CREATE INDEX IF NOT EXISTS idx_meal_logs_user_date ON public.meal_logs(user_id, local_date);

-- 3. WEIGHT LOGS TABLE
CREATE TABLE IF NOT EXISTS public.weight_logs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    logged_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    local_date DATE NOT NULL,
    weight_kg DOUBLE PRECISION NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'telegram'
);
CREATE INDEX IF NOT EXISTS idx_weight_logs_user_date ON public.weight_logs(user_id, local_date);

-- 4. APPLE HEALTH METRICS TABLE
CREATE TABLE IF NOT EXISTS public.apple_health_metrics (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    local_date DATE NOT NULL,
    steps INTEGER NOT NULL DEFAULT 0,
    active_energy_kcal DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    resting_energy_kcal DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    workout_minutes DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    phone_timezone VARCHAR(64),
    synced_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_apple_health_user_date UNIQUE (user_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_apple_health_user_date ON public.apple_health_metrics(user_id, local_date);

-- 5. DAILY SUMMARIES TABLE
CREATE TABLE IF NOT EXISTS public.daily_summaries (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    local_date DATE NOT NULL,
    total_calories_in INTEGER NOT NULL DEFAULT 0,
    total_protein_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    total_carbs_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    total_fat_g DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    active_calories_burned DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    net_calorie_balance DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    recorded_weight_kg DOUBLE PRECISION,
    moving_avg_weight_7d DOUBLE PRECISION,
    summary_text TEXT,
    next_day_recommendation TEXT,
    sent_to_telegram BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_daily_summary_user_date UNIQUE (user_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_summaries_user_date ON public.daily_summaries(user_id, local_date);
```
</details>

5. **Copy Your IPv4 Database URL:**
   * Click the **`Connect`** button at the top of your Supabase dashboard.
   * Under **Connection String -> URI**, change **Method** from `Direct connection` to **`Session pooler`** (this ensures **IPv4 compatibility** on free cloud hosts!).
   * Copy the URI (it looks like `postgresql://postgres.xxxx:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres`).
   * Replace `[YOUR-PASSWORD]` (make sure to delete the `[` and `]` brackets!) with the password you created in Step 1.2. Save this URL in Notepad.

---

### Step 2: Create Your Personal Telegram Bot (2 mins)

1. Open **Telegram** and search for **`@BotFather`** (official verified bot).
2. Send `/newbot` -> follow the prompts to give your bot a name (e.g., `My HealthPilot Coach`) and a username ending in `bot` (e.g., `my_healthpilot_bot`).
3. Copy the **HTTP API Token** (`7123456789:AAH_...`) and save it in Notepad as your `TELEGRAM_BOT_TOKEN`.
4. Next, search Telegram for **`@userinfobot`**, tap **Start**, and copy your numeric **`Id`** (e.g., `123456789`). Save this as your `ALLOWED_TELEGRAM_CHAT_IDS`.

---

### Step 3: Get a Free Google Gemini API Key (2 mins)

1. Go to **Google AI Studio**: [https://aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey)
2. Sign in with your Google account and click **Create API key**.
3. Copy the key and save it in Notepad as your `GEMINI_API_KEY`.

---

### Step 4: Deploy to Render.com for 24/7 Free Cloud Hosting (3 mins)

1. Click **Fork** at the top right of this GitHub repository to copy it to your own GitHub account.
2. Go to [https://dashboard.render.com](https://dashboard.render.com) and sign in with GitHub.
3. Click **New +** -> **Web Service** -> connect your forked `lifepilot` repository.
4. Configure the service settings:
   * **Name:** `healthpilot`
   * **Language / Runtime:** `Docker`
   * **Region:** **`Oregon (US West)`** *(⚠️ Important: Choose **Oregon (US West)** so Google AI Studio's Free Tier API never blocks your server IP with region restrictions!)*
   * **Instance Type:** **Free ($0/month)**
5. Scroll to **Environment Variables** and add these keys:

| Environment Variable | Example Value | Description |
|:---|:---|:---|
| `DATABASE_URL` | `postgresql://postgres.xxxx:MyPass123@aws-0-...pooler.supabase.com:5432/postgres` | Your Supabase **Session Pooler** URI (`postgresql://` is auto-normalized to `postgresql+asyncpg://`). |
| `TELEGRAM_BOT_TOKEN` | `7123456789:AAH_xyz...` | Your bot token from `@BotFather`. |
| `ALLOWED_TELEGRAM_CHAT_IDS` | `123456789` | Your numeric Telegram ID from `@userinfobot` (comma-separated if multiple). |
| `GEMINI_API_KEY` | `AIzaSy...` | Your free key from Google AI Studio. |
| `HEALTHPILOT_INGEST_KEY` | `my-secret-health-key-2026` | Any secret password you invent for your iPhone Shortcut webhook. |
| `DEFAULT_USER_NAME` | `Low Qian Tong` | *(Optional)* Your display name. |
| `DEFAULT_HEIGHT_CM` | `162.0` | *(Optional)* Your height in cm. |
| `DEFAULT_START_WEIGHT_KG` | `66.0` | *(Optional)* Your starting weight in kg. |
| `DEFAULT_GOAL_WEIGHT_KG` | `55.0` | *(Optional)* Your target goal weight in kg. |
| `DEFAULT_TIMEZONE` | `Asia/Singapore` | *(Optional)* Your default IANA timezone. |
| `DEFAULT_EOD_TIME` | `21:30` | *(Optional)* Local 24-hour time (`HH:MM`) for nightly summary push. |

6. Click **Deploy Web Service**. Once the log says `Application startup complete`, open your Telegram bot and send **`/start`**!

---

### Step 5: Keep Your Free Cloud Server Awake 24/7 (`cron-job.org` — 1 min)

Render's free tier spins down after 15 minutes of inactivity. To keep your bot and nightly scheduler awake 24/7 for free:

1. Create a free account at [https://console.cron-job.org](https://console.cron-job.org).
2. Click **Create Cronjob**:
   * **Title:** `HealthPilot Keep-Alive`
   * **URL:** `https://<your-render-app-name>.onrender.com/api/v1/health`
   * **Schedule:** Every **10 minutes**
3. Click the **Advanced** tab:
   * Add Header: Key = `Accept`, Value = `application/json`
   * Uncheck **Save responses**
4. Click **CREATE**.

---

### Step 6: Set Up Free iPhone Apple Health Auto-Sync (iOS Shortcuts — 2 mins)

Your iPhone's built-in **Shortcuts** app can automatically send your daily **Steps**, **Active Energy**, and **Phone Timezone** to HealthPilot every night:

1. Open the **Shortcuts** app on your iPhone -> tap **`+`** -> name it **`HealthPilot Sync`**.
2. **Add Action 1 (`Find Health Samples` — Steps):**
   * Type: **`Steps`** | Start Date: **`is today`** | Turn ON **`Group by: Day`**.
3. **Add Action 2 (`Find Health Samples` — Active Energy):**
   * Type: **`Active Energy`** | Start Date: **`is today`** | Turn ON **`Group by: Day`**.
4. **Add Action 3 (`Format Date` — Today's Date):**
   * Date: **`Current Date`** | Date Format: **`Custom`** -> Format String: **`yyyy-MM-dd`**.
5. **Add Action 4 (`Format Date` — Phone IANA Timezone):**
   * Date: **`Current Date`** *(make sure to select `Current Date`, not `Formatted Date`!)* | Date Format: **`Custom`** -> Format String: **`VV`**.
6. **Add Action 5 (`Get Contents of URL`):**
   * **URL:** `https://<your-render-app-name>.onrender.com/api/v1/apple-health/ingest`
   * **Method:** `POST`
   * **Headers:** Tap **Add new header** ONCE (create **one single row**):
     * Left side (`Key`): `X-API-Key`
     * Right side (`Text`): `<your HEALTHPILOT_INGEST_KEY>`
   * **Request Body:** `JSON` -> Add these 4 fields:
     * `local_date` (Text): Select the `yyyy-MM-dd` Formatted Date from Action 3
     * `steps` (Number): Select the Steps Health Samples from Action 1
     * `active_energy_kcal` (Number): Select the Active Energy Health Samples from Action 2
     * `phone_timezone` (Text): Select the `VV` Formatted Date from Action 4
7. Tap **Play (▶️)** to grant HealthKit read permission and verify it returns `{"status": "ok", ...}`.
8. **Automate Nightly:** Go to the **Automation** tab in Shortcuts -> tap **`+`** -> **Time of Day** (`21:15` / 9:15 PM, Daily, **Run Immediately**) -> select **`HealthPilot Sync`**.

---

## 🏛️ System Architecture & Engineering Overview

HealthPilot is architected as a **Clean Modular Monolith** using Python 3.11+, FastAPI, SQLAlchemy 2.0 Async, and Pydantic v2.

```text
+-----------------------------------------------------------------------------------+
|                               EXTERNAL CLIENTS                                    |
|                                                                                   |
|   [Telegram App (iOS / Desktop)]               [iPhone Apple Health + Shortcuts]  |
|    - Meal Photos & Natural Language Chat        - Auto-syncs Steps, Active kcal,  |
|    - /weight, /meals, /undo, /summary, /trends    Weight & Dynamic Phone Timezone |
+------------------+---------------------------------------------+------------------+
                   | (Async Long-Polling)                        | (HTTPS POST + X-API-Key)
                   v                                             v
+-----------------------------------------------------------------------------------+
|                        HEALTHPILOT MODULAR MONOLITH (FastAPI)                     |
|                                                                                   |
|  +----------------------------------+       +----------------------------------+  |
|  |       app/bot/telegram_bot.py    |       |       app/api/routes.py          |  |
|  | - Slash Commands & Auth Guard    |       | - GET  /api/v1/health            |  |
|  | - Natural Language Intent Router |       | - GET  /api/v1/ai-status         |  |
|  | - Photo Upload & Chart Dispatch  |       | - POST /api/v1/apple-health/...  |  |
|  +----------------+-----------------+       +-----------------+----------------+  |
|                   +---------------------+---------------------+                   |
|                                         v                                         |
|  +-----------------------------------------------------------------------------+  |
|  |                      app/services/ (Domain Layer)                           |  |
|  |  - vision_service.py     : Multi-Model Gemini/Gemma Cascade & Auto-Retry    |  |
|  |  - coach_service.py      : Daily Summary & Context-Aware AI Coach Q&A       |  |
|  |  - nutrition_math.py     : Mifflin-St Jeor BMR/TDEE, BMI & 7d Moving Avg    |  |
|  |  - chart_service.py      : In-Memory Matplotlib PNG Renderer (BytesIO)      |  |
|  |  - scheduler_service.py  : Dynamic Timezone EOD Dispatcher (Idempotent)     |  |
|  +--------------------------------------+--------------------------------------+  |
|                                         v                                         |
|  +-----------------------------------------------------------------------------+  |
|  |                 app/db/ (SQLAlchemy 2.0 Async Persistence)                  |  |
|  |  - Production: Supabase PostgreSQL (asyncpg)                                |  |
|  |  - Test Suite: Offline In-Memory SQLite (sqlite+aiosqlite:///:memory:)      |  |
|  +-----------------------------------------------------------------------------+  |
+-----------------------------------------------------------------------------------+
```

### Repository Structure

```text
lifepilot/
├── app/
│   ├── main.py                      # FastAPI application & lifespan (starts Bot + EOD Scheduler)
│   ├── config.py                    # Pydantic Settings (.env loader & default profile constants)
│   ├── api/
│   │   └── routes.py                # REST API endpoints (/api/v1/*)
│   ├── bot/
│   │   └── telegram_bot.py          # Telegram long-polling loop, command & NL intent handlers
│   ├── db/
│   │   ├── models.py                # SQLAlchemy 2.0 ORM models (5 core tables)
│   │   └── session.py               # Async engine & session factory
│   ├── schemas/
│   │   ├── health.py                # Pydantic schemas for Apple Health, Weight, Meals, Users
│   │   └── coaching.py              # Pydantic schemas for VisionMealAnalysis & DailyCoachingReport
│   └── services/
│       ├── nutrition_math.py        # Deterministic BMI, BMR/TDEE, calorie targets & projections
│       ├── health_ingest_service.py # Apple Health upsert, dynamic timezone sync & weight logging
│       ├── vision_service.py        # Gemini/Gemma multimodal cascade, MIME detection & diagnostics
│       ├── coach_service.py         # Daily summary aggregation & conversational coaching engine
│       ├── chart_service.py         # In-memory Matplotlib PNG trend chart generator
│       └── scheduler_service.py     # Timezone-aware nightly summary loop with deduplication
├── tests/
│   ├── conftest.py                  # Offline test isolation fixtures
│   ├── test_models_and_math.py      # ORM schema & nutrition math unit tests
│   ├── test_apple_health_api.py     # Apple Health webhook auth, timezone travel & upsert tests
│   ├── test_vision_and_charts.py    # Gemini cascade, 400 retry, MIME & PNG chart tests
│   └── test_bot_and_scheduler.py    # Telegram commands, NL intents & multi-TZ scheduler tests
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── pytest.ini
└── .env.example
```

### REST API Reference

| Method | Endpoint | Auth | Description |
|:---|:---|:---|:---|
| `GET` | `/api/v1/health` | Public | Lightweight keep-alive health check (`{"status": "ok", "service": "HealthPilot"}`). |
| `GET` | `/api/v1/ai-status` | Public | Live Gemini/Gemma connectivity diagnostic report and active model status. |
| `POST` | `/api/v1/apple-health/ingest` | `X-API-Key` Header | Ingests daily steps, active kcal, weight, and dynamic `phone_timezone` from iOS Shortcuts. |
| `POST` | `/api/v1/weight` | App Session | Logs a weight entry (`weight_kg`) and returns delta to goal + 7-day moving average. |
| `GET` | `/api/v1/users/me/progress` | App Session | Returns user profile, current BMI, weight history, and today's Apple Health activity. |
| `POST` | `/api/v1/meals/photo` | App Session | Accepts raw image bytes + optional `?caption=`, analyzes via Gemini Vision, and logs meal. |
| `GET` | `/api/v1/summary/daily` | App Session | Generates and returns the structured `DailyCoachingReport` for `?date=YYYY-MM-DD`. |
| `GET` | `/api/v1/charts/weight.png` | App Session | Returns an in-memory rendered `image/png` weight trend chart. |

---

## 💻 Local Development & Running Tests (For Developers)

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy .env.example to .env and fill in your keys
cp .env.example .env

# 4. Run the FastAPI server + Telegram Bot locally
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# 5. Run the automated offline test suite (37 tests, uses in-memory SQLite)
pytest -v
```

### Run via Docker Compose
```bash
docker compose up --build -d
```

---

## 👤 Author

**Low Qian Tong**
* GitHub: [@WuuGee](https://github.com/WuuGee)
* LinkedIn: [Low Qian Tong](https://www.linkedin.com/in/qian-tong-low)
