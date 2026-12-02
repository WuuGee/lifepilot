from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class UserProfileSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    telegram_chat_id: int | None = None
    name: str = "Low Qian Tong"
    height_cm: float = 162.0
    start_weight_kg: float = 66.0
    current_weight_kg: float = 66.0
    goal_weight_kg: float = 55.0
    daily_calorie_target: int | None = None
    daily_protein_target_g: int | None = None
    timezone: str = "Asia/Singapore"
    eod_summary_time: str = "21:30"


class MealLogCreate(BaseModel):
    meal_type: str = "snack"
    description: str | None = None
    calories: int = Field(default=0, ge=0)
    protein_g: float = Field(default=0.0, ge=0)
    carbs_g: float = Field(default=0.0, ge=0)
    fat_g: float = Field(default=0.0, ge=0)
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    ai_feedback: str | None = None


class WeightLogCreate(BaseModel):
    weight_kg: float = Field(gt=0, lt=500)
    source: str = "telegram"


class AppleHealthIngestPayload(BaseModel):
    local_date: date
    steps: int = Field(default=0, ge=0)
    active_energy_kcal: float = Field(default=0.0, ge=0)
    resting_energy_kcal: float = Field(default=0.0, ge=0)
    workout_minutes: float = Field(default=0.0, ge=0)
    phone_timezone: str | None = None
    weight_kg: float | None = Field(default=None, gt=0, lt=500)


class DailySummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    local_date: date
    total_calories_in: int = 0
    total_protein_g: float = 0.0
    total_carbs_g: float = 0.0
    total_fat_g: float = 0.0
    active_calories_burned: float = 0.0
    net_calorie_balance: float = 0.0
    recorded_weight_kg: float | None = None
    moving_avg_weight_7d: float | None = None
    summary_text: str | None = None
    next_day_recommendation: str | None = None
    sent_to_telegram: bool = False
    created_at: datetime | None = None
