from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(100), default="Low Qian Tong")
    height_cm: Mapped[float] = mapped_column(Float, default=162.0)
    start_weight_kg: Mapped[float] = mapped_column(Float, default=66.0)
    current_weight_kg: Mapped[float] = mapped_column(Float, default=66.0)
    goal_weight_kg: Mapped[float] = mapped_column(Float, default=55.0)
    daily_calorie_target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_protein_target_g: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Singapore")
    eod_summary_time: Mapped[str] = mapped_column(String(5), default="21:30")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class MealLog(Base):
    __tablename__ = "meal_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    logged_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    local_date: Mapped[date] = mapped_column(Date, index=True)
    meal_type: Mapped[str] = mapped_column(String(20), default="snack")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    calories: Mapped[int] = mapped_column(Integer, default=0)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ai_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)


class WeightLog(Base):
    __tablename__ = "weight_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    logged_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    local_date: Mapped[date] = mapped_column(Date, index=True)
    weight_kg: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(20), default="telegram")


class AppleHealthMetric(Base):
    __tablename__ = "apple_health_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    local_date: Mapped[date] = mapped_column(Date, index=True)
    steps: Mapped[int] = mapped_column(Integer, default=0)
    active_energy_kcal: Mapped[float] = mapped_column(Float, default=0.0)
    resting_energy_kcal: Mapped[float] = mapped_column(Float, default=0.0)
    workout_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    phone_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    synced_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class DailySummary(Base):
    __tablename__ = "daily_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    local_date: Mapped[date] = mapped_column(Date, index=True)
    total_calories_in: Mapped[int] = mapped_column(Integer, default=0)
    total_protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    total_carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    total_fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    active_calories_burned: Mapped[float] = mapped_column(Float, default=0.0)
    net_calorie_balance: Mapped[float] = mapped_column(Float, default=0.0)
    recorded_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    moving_avg_weight_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_day_recommendation: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_to_telegram: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
