from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.models import (
    AppleHealthMetric,
    Base,
    DailySummary,
    MealLog,
    User,
    WeightLog,
)
from app.db.session import normalize_database_url
from app.schemas.health import (
    AppleHealthIngestPayload,
    DailySummaryResponse,
    MealLogCreate,
    UserProfileSchema,
    WeightLogCreate,
)
from app.services.nutrition_math import (
    calculate_bmi,
    calculate_bmr_tdee,
    calculate_daily_targets,
    calculate_moving_average,
    project_goal_date,
    resolve_user_local_date,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s
    engine.dispose()


def _user(s):
    u = User(telegram_chat_id=123, name="Low Qian Tong")
    s.add(u)
    s.commit()
    return u


def test_user_defaults(session):
    u = _user(session)
    assert u.id is not None
    assert u.height_cm == 162.0 and u.goal_weight_kg == 55.0
    assert u.start_weight_kg == 66.0 and u.current_weight_kg == 66.0
    assert u.timezone == "Asia/Singapore" and u.created_at is not None
    assert u.eod_summary_time == "21:30"
    got = session.execute(select(User)).scalar_one()
    assert got.telegram_chat_id == 123


def test_meal_log(session):
    u = _user(session)
    session.add(MealLog(user_id=u.id, local_date=date(2025, 1, 1), meal_type="lunch",
                        description="rice", calories=500, protein_g=20))
    session.commit()
    m = session.execute(select(MealLog)).scalar_one()
    assert m.calories == 500 and m.carbs_g == 0.0
    assert m.user_id == u.id and m.meal_type == "lunch"


def test_weight_log(session):
    u = _user(session)
    session.add(WeightLog(user_id=u.id, local_date=date(2025, 1, 1), weight_kg=65.5))
    session.commit()
    w = session.execute(select(WeightLog)).scalar_one()
    assert w.weight_kg == 65.5 and w.source == "telegram" and w.user_id == u.id


def test_apple_health(session):
    u = _user(session)
    session.add(AppleHealthMetric(user_id=u.id, local_date=date(2025, 1, 1), steps=8000,
                                  active_energy_kcal=300, phone_timezone="Asia/Singapore"))
    session.commit()
    a = session.execute(select(AppleHealthMetric)).scalar_one()
    assert a.steps == 8000 and a.synced_at_utc is not None and a.user_id == u.id


def test_daily_summary(session):
    u = _user(session)
    session.add(DailySummary(user_id=u.id, local_date=date(2025, 1, 1), total_calories_in=1500))
    session.commit()
    d = session.execute(select(DailySummary)).scalar_one()
    assert d.total_calories_in == 1500 and d.sent_to_telegram is False and d.user_id == u.id


def test_foreign_keys_declared():
    for model in (MealLog, WeightLog, AppleHealthMetric, DailySummary):
        fks = list(model.__table__.c.user_id.foreign_keys)
        assert len(fks) == 1 and fks[0].column.table.name == "users"


def test_normalize_url():
    assert normalize_database_url("postgresql://a/b") == "postgresql+asyncpg://a/b"
    assert normalize_database_url("postgresql+asyncpg://a/b") == "postgresql+asyncpg://a/b"
    assert normalize_database_url("sqlite+aiosqlite:///:memory:") == "sqlite+aiosqlite:///:memory:"


def test_schemas():
    p = UserProfileSchema()
    assert p.height_cm == 162.0
    assert MealLogCreate(calories=100).calories == 100
    assert WeightLogCreate(weight_kg=66).source == "telegram"
    assert AppleHealthIngestPayload(local_date="2025-01-01", steps=5).steps == 5
    assert DailySummaryResponse(local_date=date(2025, 1, 1)).sent_to_telegram is False
    with pytest.raises(ValueError):
        WeightLogCreate(weight_kg=-1)


def test_bmi():
    assert calculate_bmi(66.0, 162.0) == 25.1
    with pytest.raises(ValueError):
        calculate_bmi(0, 162)


def test_bmr_tdee():
    r = calculate_bmr_tdee(66.0, 162.0)
    assert r["bmr"] == 1371.5  # 660 + 1012.5 - 140 - 161
    assert r["tdee"] == round(1371.5 * 1.2 + 250, 1)
    assert calculate_bmr_tdee(66, 162, gender="male")["bmr"] > r["bmr"]


def test_targets():
    t = calculate_daily_targets(66.0, 55.0, 162.0)
    assert t["calorie_target"] == round(t["tdee"] - 500)
    assert t["protein_target_g"] == 88
    low = calculate_daily_targets(40, 40, 140, active_kcal=0)
    assert low["calorie_target"] >= 1200


def test_moving_average():
    assert calculate_moving_average([66, 65, 64]) == 65.0
    assert calculate_moving_average(list(range(1, 11)), window=7) == 7.0
    with pytest.raises(ValueError):
        calculate_moving_average([])


def test_project_goal_date():
    ref = date(2025, 1, 1)
    assert project_goal_date(55, 55, 500, ref) == ref
    assert project_goal_date(66, 55, 0, ref) is None
    assert project_goal_date(56, 55, 770, ref) == date(2025, 1, 11)


def test_local_date():
    utc = datetime(2025, 1, 1, 20, 0, tzinfo=timezone.utc)
    assert resolve_user_local_date(utc, "Asia/Singapore") == date(2025, 1, 2)
    assert resolve_user_local_date(utc.replace(tzinfo=None), "UTC") == date(2025, 1, 1)
