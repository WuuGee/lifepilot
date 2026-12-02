from datetime import date

from pydantic import BaseModel, Field


class VisionMealAnalysis(BaseModel):
    description: str
    meal_type: str = "snack"
    calories: int = Field(ge=0)
    protein_g: float = Field(default=0.0, ge=0)
    carbs_g: float = Field(default=0.0, ge=0)
    fat_g: float = Field(default=0.0, ge=0)
    confidence_score: float = Field(default=0.5, ge=0, le=1)
    ai_feedback: str = ""


class DailyCoachingReport(BaseModel):
    local_date: date
    total_calories_in: int
    calorie_target: int
    remaining_calories: int
    macros: dict[str, float]
    steps: int = 0
    active_kcal: float = 0.0
    current_weight_kg: float | None = None
    moving_avg_weight_7d: float | None = None
    goal_weight_kg: float
    summary_text: str
    next_day_recommendation: str
