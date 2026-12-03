from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import AppleHealthMetric, WeightLog
from app.db.session import get_session
from app.schemas.health import AppleHealthIngestPayload, UserProfileSchema, WeightLogCreate
from app.services.health_ingest_service import (
    get_or_create_default_user,
    ingest_apple_health_payload,
    log_user_weight,
)
from app.services.nutrition_math import (
    calculate_bmi,
    calculate_daily_targets,
    calculate_moving_average,
    resolve_user_local_date,
)

from datetime import date, datetime, timedelta, timezone

from fastapi import Request, Response

from app.schemas.coaching import DailyCoachingReport
from app.services.chart_service import generate_weight_trend_chart
from app.services.coach_service import generate_daily_summary
from app.services.vision_service import analyze_meal_photo, log_meal_from_analysis

from app.services import vision_service

router = APIRouter(prefix="/api/v1")


@router.get("/ai-status")
async def ai_status():
    """Live Gemini/Gemma connectivity diagnostics (no secrets exposed)."""
    report = await vision_service.diagnose_gemini_connection()
    return {"report": report,
            "last_working_model": vision_service._last_working_model,
            "last_error": vision_service._last_gemini_error}


async def _weights(session: AsyncSession, user_id: int) -> list[WeightLog]:
    res = await session.execute(select(WeightLog).where(WeightLog.user_id == user_id)
                                .order_by(WeightLog.logged_at_utc, WeightLog.id))
    return list(res.scalars().all())


@router.post("/meals/photo")
async def meal_photo(request: Request, caption: str | None = None,
                     session: AsyncSession = Depends(get_session)):
    """Raw image bytes in the request body; optional ?caption=."""
    image = await request.body()
    if not image:
        raise HTTPException(status_code=400, detail="Empty image body")
    user = await get_or_create_default_user(session)
    analysis = await analyze_meal_photo(image, caption, user.timezone)
    meal = await log_meal_from_analysis(session, user, analysis)
    return {"meal_id": meal.id, "local_date": meal.local_date.isoformat(),
            "analysis": analysis.model_dump()}


@router.get("/summary/daily", response_model=DailyCoachingReport)
async def daily_summary(date_: date | None = Query(default=None, alias="date"),
                        session: AsyncSession = Depends(get_session)):
    user = await get_or_create_default_user(session)
    s = await generate_daily_summary(session, user, date_)
    metric = (await session.execute(select(AppleHealthMetric).where(
        AppleHealthMetric.user_id == user.id,
        AppleHealthMetric.local_date == s.local_date))).scalars().first()
    target = user.daily_calorie_target or calculate_daily_targets(
        s.recorded_weight_kg or user.current_weight_kg, user.goal_weight_kg, user.height_cm,
        active_kcal=s.active_calories_burned or 250.0)["calorie_target"]
    return DailyCoachingReport(
        local_date=s.local_date, total_calories_in=s.total_calories_in, calorie_target=target,
        remaining_calories=target - s.total_calories_in,
        macros={"protein_g": s.total_protein_g, "carbs_g": s.total_carbs_g,
                "fat_g": s.total_fat_g},
        steps=metric.steps if metric else 0, active_kcal=s.active_calories_burned,
        current_weight_kg=s.recorded_weight_kg, moving_avg_weight_7d=s.moving_avg_weight_7d,
        goal_weight_kg=user.goal_weight_kg, summary_text=s.summary_text or "",
        next_day_recommendation=s.next_day_recommendation or "")


@router.get("/charts/weight.png")
async def weight_chart(session: AsyncSession = Depends(get_session)):
    user = await get_or_create_default_user(session)
    logs = await _weights(session, user.id)
    png = generate_weight_trend_chart([w.local_date for w in logs],
                                      [w.weight_kg for w in logs], user.goal_weight_kg)
    return Response(content=png, media_type="image/png")


@router.get("/health")
async def health():
    return {"status": "ok", "service": "HealthPilot"}


@router.post("/apple-health/ingest")
async def ingest(payload: AppleHealthIngestPayload,
                 x_api_key: str | None = Header(default=None),
                 session: AsyncSession = Depends(get_session)):
    expected = settings.HEALTHPILOT_INGEST_KEY
    if not expected or x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return await ingest_apple_health_payload(session, payload)


@router.post("/weight")
async def post_weight(body: WeightLogCreate, session: AsyncSession = Depends(get_session)):
    user = await get_or_create_default_user(session)
    await log_user_weight(session, user.id, body.weight_kg, source=body.source)
    logs = await _weights(session, user.id)
    return {
        "current_weight_kg": user.current_weight_kg,
        "goal_weight_kg": user.goal_weight_kg,
        "delta_to_goal_kg": round(user.current_weight_kg - user.goal_weight_kg, 2),
        "moving_avg_7d": calculate_moving_average([w.weight_kg for w in logs]),
    }


@router.get("/users/me/progress")
async def progress(session: AsyncSession = Depends(get_session)):
    user = await get_or_create_default_user(session)
    logs = await _weights(session, user.id)
    today = resolve_user_local_date(datetime.now(timezone.utc), user.timezone)
    m = (await session.execute(select(AppleHealthMetric).where(
        AppleHealthMetric.user_id == user.id,
        AppleHealthMetric.local_date == today))).scalars().first()
    activity = None
    if m is not None:
        activity = {"local_date": today.isoformat(), "steps": m.steps,
                    "active_energy_kcal": m.active_energy_kcal,
                    "resting_energy_kcal": m.resting_energy_kcal,
                    "workout_minutes": m.workout_minutes}
    return {
        "user": UserProfileSchema.model_validate(user).model_dump(),
        "bmi": calculate_bmi(user.current_weight_kg, user.height_cm),
        "weight_history": [{"local_date": w.local_date.isoformat(), "weight_kg": w.weight_kg,
                            "source": w.source} for w in logs],
        "today_activity": activity,
    }
