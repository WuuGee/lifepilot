from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import AppleHealthMetric, User, WeightLog
from app.schemas.health import AppleHealthIngestPayload
from app.services.nutrition_math import resolve_user_local_date


async def get_or_create_default_user(session: AsyncSession,
                                     telegram_chat_id: int | None = None) -> User:
    if telegram_chat_id is not None:
        user = (await session.execute(
            select(User).where(User.telegram_chat_id == telegram_chat_id))).scalars().first()
    else:
        user = (await session.execute(select(User).order_by(User.id))).scalars().first()
    if user is None:
        user = User(
            telegram_chat_id=telegram_chat_id,
            name=settings.DEFAULT_USER_NAME,
            height_cm=settings.DEFAULT_HEIGHT_CM,
            start_weight_kg=settings.DEFAULT_START_WEIGHT_KG,
            current_weight_kg=settings.DEFAULT_START_WEIGHT_KG,
            goal_weight_kg=settings.DEFAULT_GOAL_WEIGHT_KG,
            timezone=settings.DEFAULT_TIMEZONE,
            eod_summary_time=settings.DEFAULT_EOD_TIME,
        )
        session.add(user)
        await session.commit()
    return user


def _valid_tz(name: str | None) -> bool:
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except Exception:
        return False


async def log_user_weight(session: AsyncSession, user_id: int, weight_kg: float,
                          source: str = "telegram",
                          logged_at_utc: datetime | None = None) -> WeightLog:
    user = await session.get(User, user_id)
    if user is None:
        raise ValueError("user not found")
    ts = logged_at_utc or datetime.now(timezone.utc)
    log = WeightLog(user_id=user_id, logged_at_utc=ts,
                    local_date=resolve_user_local_date(ts, user.timezone),
                    weight_kg=weight_kg, source=source)
    session.add(log)
    user.current_weight_kg = weight_kg
    await session.commit()
    return log


async def ingest_apple_health_payload(session: AsyncSession,
                                      payload: AppleHealthIngestPayload) -> dict:
    user = await get_or_create_default_user(session)
    if _valid_tz(payload.phone_timezone) and payload.phone_timezone != user.timezone:
        user.timezone = payload.phone_timezone

    metric = (await session.execute(select(AppleHealthMetric).where(
        AppleHealthMetric.user_id == user.id,
        AppleHealthMetric.local_date == payload.local_date))).scalars().first()
    if metric is None:
        metric = AppleHealthMetric(user_id=user.id, local_date=payload.local_date)
        session.add(metric)
    metric.steps = payload.steps
    metric.active_energy_kcal = payload.active_energy_kcal
    metric.resting_energy_kcal = payload.resting_energy_kcal
    metric.workout_minutes = payload.workout_minutes
    metric.phone_timezone = payload.phone_timezone
    metric.synced_at_utc = datetime.now(timezone.utc)

    if payload.weight_kg is not None:
        await log_user_weight(session, user.id, payload.weight_kg, source="apple_health")
    await session.commit()
    return {
        "status": "ok",
        "local_date": payload.local_date.isoformat(),
        "steps": metric.steps,
        "active_energy_kcal": metric.active_energy_kcal,
        "resting_energy_kcal": metric.resting_energy_kcal,
        "workout_minutes": metric.workout_minutes,
        "active_timezone": user.timezone,
        "current_weight_kg": user.current_weight_kg,
    }
