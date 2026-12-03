import asyncio
import logging
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import DailySummary, MealLog, User, WeightLog
from app.services.chart_service import generate_weight_trend_chart
from app.services.coach_service import answer_coaching_question, generate_daily_summary
from app.services.health_ingest_service import get_or_create_default_user, log_user_weight
from app.services.nutrition_math import (
    calculate_daily_targets,
    calculate_moving_average,
    resolve_user_local_date,
)
from app.services.vision_service import (
    analyze_meal_photo,
    analyze_meal_text,
    log_meal_from_analysis,
)

logger = logging.getLogger(__name__)

API = "https://api.telegram.org"

HELP_TEXT = ("Send a meal photo, tell me what you ate (e.g. \"I ate chicken rice\"), or ask me "
             "anything. Commands: /start, /weight [kg], /meals, /undo, /timezone, /summary, "
             "/trends, /ai_status.")

WEIGHT_QUERY_PHRASES = ("my current weight", "what is my weight", "what's my weight",
                        "how much do i weigh", "weight status", "my weight progress",
                        "show my weight", "tell me my weight")
WEIGHT_LOG_RE = re.compile(r"(?:my weight is|weigh|logged?)\s*(\d{2,3}(?:\.\d+)?)\s*kg",
                           re.IGNORECASE)
MEAL_PREFIXES = ("logged meal:", "breakfast:", "lunch:", "dinner:", "snack:")
MEAL_PHRASES = ("i ate ", "i had ", "just ate ", "logged meal:", "breakfast:", "lunch:",
                "dinner:", "snack:")


def _meal_text(text: str) -> str | None:
    """Return the meal description if text expresses a meal-logging intent."""
    low = text.lower().strip()
    if "?" in low:
        return None
    for p in MEAL_PHRASES:
        idx = low.find(p)
        if idx != -1:
            desc = text.strip()[idx + len(p):].strip(" .!:")
            return desc or None
    return None


def is_placeholder_token(token: str) -> bool:
    t = (token or "").strip().lower()
    return not t or "paste" in t or t.startswith("your") or "placeholder" in t or ":" not in t


def _allowed_ids() -> set[int]:
    ids = set()
    for part in (settings.ALLOWED_TELEGRAM_CHAT_IDS or "").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def _targets(user: User, weight: float | None = None, active: float = 250.0) -> tuple[int, int]:
    t = calculate_daily_targets(weight or user.current_weight_kg, user.goal_weight_kg,
                                user.height_cm, active_kcal=active)
    return (user.daily_calorie_target or t["calorie_target"],
            user.daily_protein_target_g or t["protein_target_g"])


class TelegramBot:
    def __init__(self, token: str, session_factory):
        self.token = token
        self.session_factory = session_factory
        self.offset = 0

    # ---- Telegram HTTP helpers -------------------------------------------------
    @property
    def _base(self) -> str:
        return f"{API}/bot{self.token}"

    async def send_message(self, chat_id: int, text: str) -> None:
        async with httpx.AsyncClient(timeout=30) as c:
            await c.post(f"{self._base}/sendMessage", json={"chat_id": chat_id, "text": text})

    async def send_photo(self, chat_id: int, png: bytes, caption: str = "") -> None:
        async with httpx.AsyncClient(timeout=30) as c:
            await c.post(f"{self._base}/sendPhoto", data={"chat_id": str(chat_id),
                                                         "caption": caption},
                         files={"photo": ("chart.png", png, "image/png")})

    async def download_photo(self, file_id: str) -> bytes:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{self._base}/getFile", params={"file_id": file_id})
            r.raise_for_status()
            path = r.json()["result"]["file_path"]
            f = await c.get(f"{API}/file/bot{self.token}/{path}")
            f.raise_for_status()
            return f.content

    async def send_eod(self, user: User, summary: DailySummary, png: bytes) -> None:
        if user.telegram_chat_id is None:
            return
        await self.send_message(user.telegram_chat_id, self.format_summary(summary))
        await self.send_photo(user.telegram_chat_id, png, "Weight trend")

    # ---- polling ---------------------------------------------------------------
    async def run_polling(self) -> None:
        while True:
            try:
                async with httpx.AsyncClient(timeout=40) as c:
                    r = await c.get(f"{self._base}/getUpdates",
                                    params={"offset": self.offset, "timeout": 25})
                    r.raise_for_status()
                    updates = r.json().get("result", [])
                for u in updates:
                    self.offset = u["update_id"] + 1
                    try:
                        await self.handle_update(u)
                    except Exception:
                        logger.exception("Failed handling update")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Polling error: %s", type(exc).__name__)
                await asyncio.sleep(5)

    # ---- handlers --------------------------------------------------------------
    @staticmethod
    def format_summary(s: DailySummary) -> str:
        return (f"📊 Daily summary ({s.local_date})\n{s.summary_text}\n\n"
                f"💡 Tomorrow: {s.next_day_recommendation}")

    async def _help(self, session, chat_id, args):
        await self.send_message(chat_id, HELP_TEXT)

    async def _ai_status(self, session, chat_id, args):
        from app.services import vision_service
        try:
            report = await vision_service.diagnose_gemini_connection()
        except Exception as exc:  # diagnostics must never crash the bot
            report = f"AI diagnostics failed: {type(exc).__name__}"
        await self.send_message(chat_id, report)

    async def _get_user(self, session: AsyncSession, chat_id: int) -> User:
        user = (await session.execute(
            select(User).where(User.telegram_chat_id == chat_id))).scalars().first()
        if user is None:
            unlinked = (await session.execute(select(User).where(
                User.telegram_chat_id.is_(None)).order_by(User.id))).scalars().first()
            if unlinked is not None:
                unlinked.telegram_chat_id = chat_id
                await session.commit()
                user = unlinked
            else:
                user = await get_or_create_default_user(session, chat_id)
        return user

    async def handle_update(self, update: dict) -> None:
        msg = update.get("message")
        if not msg:
            return
        chat_id = msg["chat"]["id"]
        allowed = _allowed_ids()
        if allowed and chat_id not in allowed:
            await self.send_message(chat_id, "Sorry, you are not authorised to use this bot.")
            return
        async with self.session_factory() as session:
            if msg.get("photo"):
                await self._on_photo(session, chat_id, msg)
                return
            text = (msg.get("text") or "").strip()
            if not text:
                await self.send_message(chat_id, HELP_TEXT)
                return
            if not text.startswith("/"):
                await self._on_text(session, chat_id, text)
                return
            parts = text.split()
            cmd = parts[0].split("@")[0].lower()
            args = parts[1:]
            handler = {"/start": self._start, "/weight": self._weight,
                       "/timezone": self._timezone, "/summary": self._summary,
                       "/trends": self._trends, "/meals": self._meals,
                       "/undo": self._undo, "/help": self._help,
                       "/ai_status": self._ai_status, "/debug_ai": self._ai_status}.get(cmd)
            if handler is None:
                await self.send_message(chat_id, "Unknown command. " + HELP_TEXT)
                return
            await handler(session, chat_id, args)

    async def _start(self, session, chat_id, args):
        user = await self._get_user(session, chat_id)
        cal, protein = _targets(user)
        await self.send_message(
            chat_id,
            f"Hi {user.name}! 👋 HealthPilot is linked to this chat.\n"
            f"Current weight: {user.current_weight_kg:.1f}kg\n"
            f"Goal: {user.goal_weight_kg:.1f}kg\n"
            f"Daily targets: {cal} kcal, {protein}g protein\n"
            f"Timezone: {user.timezone}")

    async def _weight(self, session, chat_id, args):
        if not args:
            await self._weight_status(session, chat_id)
            return
        try:
            kg = float(args[0].lower().removesuffix("kg"))
            if not 20 <= kg <= 400:
                raise ValueError
        except ValueError:
            await self.send_message(chat_id, "Usage: /weight <kg>, e.g. /weight 65.3")
            return
        await self._log_weight(session, chat_id, kg)

    async def _weight_status(self, session, chat_id):
        user = await self._get_user(session, chat_id)
        ws = (await session.execute(select(WeightLog).where(WeightLog.user_id == user.id)
                                    .order_by(WeightLog.logged_at_utc, WeightLog.id))
              ).scalars().all()
        weights = [w.weight_kg for w in ws] or [user.current_weight_kg]
        avg = calculate_moving_average(weights)
        delta = round(user.current_weight_kg - user.goal_weight_kg, 1)
        goal_txt = (f"{delta:.1f}kg to go" if delta > 0 else
                    f"goal reached ({-delta:.1f}kg below goal)")
        lines = [f"⚖️ Weight status for {user.name}",
                 f"Current: {user.current_weight_kg:.1f}kg",
                 f"Start: {user.start_weight_kg:.1f}kg",
                 f"Goal: {user.goal_weight_kg:.1f}kg ({goal_txt})",
                 f"7-day moving average: {avg}kg"]
        if ws:
            lines.append("Recent entries:")
            lines += [f"{w.local_date.isoformat()}: {w.weight_kg:.1f}kg" for w in ws[-5:][::-1]]
        else:
            lines.append("No weigh-ins logged yet. Use /weight <kg> to log one.")
        await self.send_message(chat_id, "\n".join(lines))

    async def _log_weight(self, session, chat_id, kg: float):
        user = await self._get_user(session, chat_id)
        await log_user_weight(session, user.id, kg, source="telegram")
        ws = (await session.execute(select(WeightLog).where(WeightLog.user_id == user.id)
                                    .order_by(WeightLog.logged_at_utc, WeightLog.id))
              ).scalars().all()
        avg = calculate_moving_average([w.weight_kg for w in ws])
        delta = round(kg - user.goal_weight_kg, 1)
        goal_txt = (f"{delta:.1f}kg to go" if delta > 0 else
                    f"goal reached ({-delta:.1f}kg below goal)")
        await self.send_message(
            chat_id, f"Logged {kg:.1f}kg. {goal_txt} to your {user.goal_weight_kg:.1f}kg goal."
            .replace(" to go to your", " to go to your")
            + f"\n7-day moving average: {avg}kg")

    async def _timezone(self, session, chat_id, args):
        try:
            ZoneInfo(args[0])
        except Exception:
            await self.send_message(chat_id, "Usage: /timezone <IANA name>, e.g. "
                                             "/timezone Asia/Singapore")
            return
        user = await self._get_user(session, chat_id)
        user.timezone = args[0]
        await session.commit()
        await self.send_message(chat_id, f"Timezone updated to {args[0]}.")

    async def _summary(self, session, chat_id, args):
        user = await self._get_user(session, chat_id)
        s = await generate_daily_summary(session, user)
        await self.send_message(chat_id, self.format_summary(s))

    async def _trends(self, session, chat_id, args):
        user = await self._get_user(session, chat_id)
        ws = (await session.execute(select(WeightLog).where(WeightLog.user_id == user.id)
                                    .order_by(WeightLog.logged_at_utc, WeightLog.id))
              ).scalars().all()
        png = generate_weight_trend_chart([w.local_date for w in ws],
                                          [w.weight_kg for w in ws], user.goal_weight_kg)
        await self.send_photo(chat_id, png, "Weight trend")

    async def _today_meals(self, session, user: User) -> list[MealLog]:
        today = resolve_user_local_date(datetime.now(timezone.utc), user.timezone)
        return list((await session.execute(select(MealLog).where(
            MealLog.user_id == user.id, MealLog.local_date == today)
            .order_by(MealLog.logged_at_utc, MealLog.id))).scalars().all())

    async def _meals(self, session, chat_id, args):
        user = await self._get_user(session, chat_id)
        meals = await self._today_meals(session, user)
        if not meals:
            await self.send_message(chat_id, "No meals logged today yet. Send a meal photo or "
                                             "tell me what you ate!")
            return
        s = await generate_daily_summary(session, user, meals[0].local_date)
        cal_target, _ = _targets(user, s.recorded_weight_kg, s.active_calories_burned or 250.0)
        total = sum(m.calories for m in meals)
        lines = [f"🍽 Meals today ({meals[0].local_date})"]
        for i, m in enumerate(meals, 1):
            lines.append(f"{i}. {m.description} ({m.meal_type}) — {m.calories} kcal | "
                         f"P {m.protein_g}g | C {m.carbs_g}g | F {m.fat_g}g")
        lines.append(f"Total: {total} / {cal_target} kcal (remaining {cal_target - total} kcal)")
        await self.send_message(chat_id, "\n".join(lines))

    async def _undo(self, session, chat_id, args):
        user = await self._get_user(session, chat_id)
        today = resolve_user_local_date(datetime.now(timezone.utc), user.timezone)
        meal = (await session.execute(select(MealLog).where(
            MealLog.user_id == user.id, MealLog.local_date == today)
            .order_by(MealLog.logged_at_utc.desc(), MealLog.id.desc()))).scalars().first()
        if meal is None:
            await self.send_message(chat_id, "No meals logged today to undo.")
            return
        desc, kcal = meal.description, meal.calories
        await session.delete(meal)
        await session.commit()
        s = await generate_daily_summary(session, user, today)
        cal_target, _ = _targets(user, s.recorded_weight_kg, s.active_calories_burned or 250.0)
        remaining = cal_target - s.total_calories_in
        await self.send_message(chat_id, f"Removed last meal: {desc} ({kcal} kcal). "
                                         f"Remaining today: {remaining} kcal.")

    async def _on_text(self, session, chat_id, text: str):
        low = text.lower()
        m = WEIGHT_LOG_RE.search(text)
        if m:
            kg = float(m.group(1))
            if 20 <= kg <= 400:
                await self._log_weight(session, chat_id, kg)
                return
        if any(p in low for p in WEIGHT_QUERY_PHRASES):
            await self._weight_status(session, chat_id)
            return
        desc = _meal_text(text)
        if desc:
            user = await self._get_user(session, chat_id)
            analysis = await analyze_meal_text(desc, user.timezone)
            prefix = low.strip().split(":", 1)[0]
            if low.strip().startswith(MEAL_PREFIXES) and prefix in {"breakfast", "lunch",
                                                                    "dinner", "snack"}:
                analysis = analysis.model_copy(update={"meal_type": prefix})
            await self._log_and_reply(session, chat_id, user, analysis)
            return
        user = await self._get_user(session, chat_id)
        if low.strip() in {"help", "hi", "hello", "hey"}:
            await self.send_message(chat_id, f"Hi {user.name}! 👋 {HELP_TEXT}")
            return
        reply = await answer_coaching_question(session, user, text)
        await self.send_message(chat_id, reply)

    async def _on_photo(self, session, chat_id, msg):
        user = await self._get_user(session, chat_id)
        file_id = msg["photo"][-1]["file_id"]
        image = await self.download_photo(file_id)
        analysis = await analyze_meal_photo(image, msg.get("caption"), user.timezone)
        await self._log_and_reply(session, chat_id, user, analysis)

    async def _log_and_reply(self, session, chat_id, user, analysis):
        meal = await log_meal_from_analysis(session, user, analysis)
        s = await generate_daily_summary(session, user, meal.local_date)
        cal_target, _ = _targets(user, s.recorded_weight_kg, s.active_calories_burned or 250.0)
        remaining = cal_target - s.total_calories_in
        await self.send_message(
            chat_id,
            f"🍽 {analysis.description} ({analysis.meal_type})\n"
            f"{analysis.calories} kcal | P {analysis.protein_g}g | C {analysis.carbs_g}g | "
            f"F {analysis.fat_g}g\n"
            f"{analysis.ai_feedback}\n"
            f"Remaining today: {remaining} kcal of {cal_target}")
