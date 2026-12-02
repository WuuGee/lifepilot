from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppleHealthMetric, DailySummary, MealLog, User, WeightLog
from app.services.nutrition_math import (
    calculate_daily_targets,
    calculate_moving_average,
    resolve_user_local_date,
)


async def generate_daily_summary(session: AsyncSession, user: User,
                                 target_date: date | None = None) -> DailySummary:
    d = target_date or resolve_user_local_date(datetime.now(timezone.utc), user.timezone)

    meals = (await session.execute(select(MealLog).where(
        MealLog.user_id == user.id, MealLog.local_date == d))).scalars().all()
    metric = (await session.execute(select(AppleHealthMetric).where(
        AppleHealthMetric.user_id == user.id, AppleHealthMetric.local_date == d)
        .order_by(AppleHealthMetric.id.desc()))).scalars().first()
    weights = list((await session.execute(select(WeightLog).where(
        WeightLog.user_id == user.id, WeightLog.local_date <= d)
        .order_by(WeightLog.logged_at_utc, WeightLog.id))).scalars().all())

    cals = sum(m.calories for m in meals)
    protein = round(sum(m.protein_g for m in meals), 1)
    carbs = round(sum(m.carbs_g for m in meals), 1)
    fat = round(sum(m.fat_g for m in meals), 1)
    steps = metric.steps if metric else 0
    active = metric.active_energy_kcal if metric else 0.0

    latest_w = weights[-1].weight_kg if weights else None
    avg = calculate_moving_average([w.weight_kg for w in weights]) if weights else None
    ref_w = latest_w if latest_w is not None else user.current_weight_kg

    targets = calculate_daily_targets(ref_w, user.goal_weight_kg, user.height_cm,
                                      active_kcal=active or 250.0)
    target = user.daily_calorie_target or targets["calorie_target"]
    protein_target = user.daily_protein_target_g or targets["protein_target_g"]
    remaining = target - cals

    parts = [f"🍽 Calories: {cals} / {target} kcal "
             f"({'%d left' % remaining if remaining >= 0 else '%d over' % -remaining})",
             f"🥩 Macros: P {protein}g / {protein_target}g · C {carbs}g · F {fat}g"]
    if not meals:
        parts.append("📝 No meals logged today.")
    parts.append(f"🚶 Activity: {steps} steps, {round(active)} active kcal")
    if latest_w is not None:
        parts.append(f"⚖️ Weight: {latest_w}kg (7d avg {avg}kg, goal {user.goal_weight_kg}kg)")
    summary = "\n".join(parts)

    recs = []
    if not meals:
        recs.append("Log all meals tomorrow so coaching is accurate.")
    elif remaining < -100:
        recs.append(f"You went {-remaining} kcal over; aim for about {max(1200, target - 100)} kcal "
                    "tomorrow with lighter dinner portions.")
    elif remaining > 400:
        recs.append("You under-ate; don't skip meals, add a balanced snack to hit your target.")
    else:
        recs.append(f"Great calorie control; keep to ~{target} kcal tomorrow.")
    if meals and protein < protein_target:
        recs.append(f"Add ~{round(protein_target - protein)}g more protein (eggs, tofu, lean meat).")
    if steps < 7000:
        recs.append("Try for 7,000+ steps with a post-meal walk.")
    recommendation = " ".join(recs)

    net = cals - active
    row = (await session.execute(select(DailySummary).where(
        DailySummary.user_id == user.id, DailySummary.local_date == d))).scalars().first()
    if row is None:
        row = DailySummary(user_id=user.id, local_date=d)
        session.add(row)
    row.total_calories_in = cals
    row.total_protein_g = protein
    row.total_carbs_g = carbs
    row.total_fat_g = fat
    row.active_calories_burned = active
    row.net_calorie_balance = net
    row.recorded_weight_kg = latest_w
    row.moving_avg_weight_7d = avg
    row.summary_text = summary
    row.next_day_recommendation = recommendation
    await session.commit()
    await session.refresh(row)
    return row


async def build_coaching_context(session: AsyncSession, user: User) -> dict:
    d = resolve_user_local_date(datetime.now(timezone.utc), user.timezone)
    meals = (await session.execute(select(MealLog).where(
        MealLog.user_id == user.id, MealLog.local_date == d))).scalars().all()
    metric = (await session.execute(select(AppleHealthMetric).where(
        AppleHealthMetric.user_id == user.id, AppleHealthMetric.local_date == d)
        .order_by(AppleHealthMetric.id.desc()))).scalars().first()
    active = metric.active_energy_kcal if metric else 0.0
    targets = calculate_daily_targets(user.current_weight_kg, user.goal_weight_kg,
                                      user.height_cm, active_kcal=active or 250.0)
    cal_target = user.daily_calorie_target or targets["calorie_target"]
    protein_target = user.daily_protein_target_g or targets["protein_target_g"]
    cals = sum(m.calories for m in meals)
    protein = round(sum(m.protein_g for m in meals), 1)
    return {
        "date": d.isoformat(), "name": user.name,
        "calories": cals, "calorie_target": cal_target, "remaining": cal_target - cals,
        "protein_g": protein, "protein_target_g": protein_target,
        "steps": metric.steps if metric else 0, "active_kcal": round(active),
        "current_weight_kg": user.current_weight_kg, "goal_weight_kg": user.goal_weight_kg,
        "meals": [m.description for m in meals],
    }


def _context_text(c: dict) -> str:
    return (f"Date {c['date']}. Calories eaten {c['calories']} of {c['calorie_target']} kcal "
            f"target ({c['remaining']} remaining). Protein {c['protein_g']}g of "
            f"{c['protein_target_g']}g. Steps {c['steps']}, active {c['active_kcal']} kcal. "
            f"Current weight {c['current_weight_kg']:.1f}kg, goal {c['goal_weight_kg']:.1f}kg. "
            f"Meals today: {', '.join(c['meals']) or 'none'}.")


def _offline_coaching_reply(c: dict, question: str) -> str:
    q = question.lower()
    remaining = c["remaining"]
    protein_gap = max(0, round(c["protein_target_g"] - c["protein_g"]))
    lines = [f"📊 Today: {c['calories']} / {c['calorie_target']} kcal eaten, "
             f"{c['protein_g']}g / {c['protein_target_g']}g protein, {c['steps']} steps.",
             f"⚖️ Weight: {c['current_weight_kg']:.1f}kg → goal {c['goal_weight_kg']:.1f}kg "
             f"({max(0.0, c['current_weight_kg'] - c['goal_weight_kg']):.1f}kg to go)."]
    if any(w in q for w in ("eat", "dinner", "lunch", "breakfast", "snack", "food", "meal")):
        if remaining <= 150:
            tip = ("You're close to/over today's budget — go light: a clear soup, salad, or "
                   "steamed veggies with tofu.")
        elif remaining < 500:
            tip = (f"You have ~{remaining} kcal left — try sliced fish soup, yong tau foo (soup), "
                   "or grilled chicken with greens.")
        else:
            tip = (f"You have ~{remaining} kcal left — a balanced plate like chicken rice "
                   "(less rice, no skin) or brown rice with lean protein and vegetables fits well.")
        if protein_gap > 10:
            tip += f" Prioritise protein (~{protein_gap}g still needed)."
    else:
        if remaining < -100:
            tip = f"You're {-remaining} kcal over target; keep the rest of today light and go for a walk."
        elif protein_gap > 10:
            tip = f"Good progress! Aim for ~{protein_gap}g more protein today (eggs, tofu, lean meat)."
        else:
            tip = f"You're on track with {remaining} kcal remaining — keep it up!"
        if c["steps"] < 7000:
            tip += " A 20-minute walk would help you reach 7,000+ steps."
    lines.append(f"💡 {tip}")
    return "\n".join(lines)


COACH_PROMPT = (
    "You are HealthPilot, a friendly, concise weight-loss coach for a Singapore-based user. "
    "Answer the user's message in under 120 words using their actual stats below. "
    "Be specific and practical (local hawker options welcome).\n"
)


async def answer_coaching_question(session: AsyncSession, user: User, text: str) -> str:
    from app.services.vision_service import _is_placeholder, gemini_api_key, gemini_generate

    c = await build_coaching_context(session, user)
    if not _is_placeholder(gemini_api_key()):
        prompt = f"{COACH_PROMPT}User stats: {_context_text(c)}\nUser message: {text}"
        try:
            reply = str(await gemini_generate([{"text": prompt}])).strip()
            if reply:
                return reply
        except Exception:
            pass
    return _offline_coaching_reply(c, text)
