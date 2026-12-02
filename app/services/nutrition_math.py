from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

KCAL_PER_KG = 7700.0


def calculate_bmi(weight_kg: float, height_cm: float) -> float:
    if weight_kg <= 0 or height_cm <= 0:
        raise ValueError("weight and height must be positive")
    m = height_cm / 100.0
    return round(weight_kg / (m * m), 1)


def calculate_bmr_tdee(weight_kg: float, height_cm: float, age: int = 28,
                       gender: str = "female", active_kcal: float = 250.0) -> dict:
    """Mifflin-St Jeor BMR; TDEE = BMR * 1.2 (sedentary) + active kcal."""
    offset = 5 if gender.lower() == "male" else -161
    bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + offset
    tdee = bmr * 1.2 + active_kcal
    return {"bmr": round(bmr, 1), "tdee": round(tdee, 1)}


def calculate_daily_targets(weight_kg: float, goal_weight_kg: float, height_cm: float,
                            active_kcal: float = 250.0) -> dict:
    r = calculate_bmr_tdee(weight_kg, height_cm, active_kcal=active_kcal)
    deficit = 500 if weight_kg > goal_weight_kg else 0
    calorie_target = max(1200, round(r["tdee"] - deficit))
    return {
        "bmr": r["bmr"],
        "tdee": r["tdee"],
        "deficit_kcal": deficit,
        "calorie_target": calorie_target,
        "protein_target_g": round(1.6 * goal_weight_kg),
    }


def calculate_moving_average(weights: list[float], window: int = 7) -> float:
    if not weights:
        raise ValueError("weights must not be empty")
    recent = weights[-window:]
    return round(sum(recent) / len(recent), 2)


def project_goal_date(current_weight_kg: float, goal_weight_kg: float,
                      avg_daily_deficit_kcal: float, reference_date: date) -> date | None:
    if current_weight_kg <= goal_weight_kg:
        return reference_date
    if avg_daily_deficit_kcal <= 0:
        return None
    days = round((current_weight_kg - goal_weight_kg) * KCAL_PER_KG / avg_daily_deficit_kcal)
    return reference_date + timedelta(days=days)


def resolve_user_local_date(utc_dt: datetime, timezone_name: str) -> date:
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)
    return utc_dt.astimezone(ZoneInfo(timezone_name)).date()
