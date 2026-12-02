from datetime import date, datetime, timezone

import httpx
import pytest


from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db.models import Base, DailySummary
from app.db.session import get_session, make_session_factory
from app.main import app
from app.services import vision_service
from app.services.chart_service import (
    generate_calorie_trend_chart,
    generate_weight_trend_chart,
)
from app.services.coach_service import generate_daily_summary
from app.services.health_ingest_service import get_or_create_default_user
from app.services.vision_service import analyze_meal_photo, log_meal_from_analysis

PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def client(factory, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

    async def override():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_session] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_fallback_analysis(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "your_key_here")
    a = await analyze_meal_photo(b"img", "chicken rice")
    assert a.calories == 600 and a.meal_type in {"breakfast", "lunch", "dinner", "snack"}
    b = await analyze_meal_photo(b"img", None)
    assert b.calories > 0


async def test_gemini_parse_and_failure(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "realkey")
    payload = {"candidates": [{"content": {"parts": [{"text":
        '```json\n{"description":"Laksa","meal_type":"lunch","calories":590,"protein_g":20,'
        '"carbs_g":60,"fat_g":30,"confidence_score":0.8,"ai_feedback":"ok"}\n```'}]}}]}

    class FakeResp:
        def raise_for_status(self): pass
        def json(self): return payload

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return FakeResp()

    monkeypatch.setattr(vision_service.httpx, "AsyncClient", FakeClient)
    a = await analyze_meal_photo(b"img")
    assert a.description == "Laksa" and a.calories == 590

    class BadClient(FakeClient):
        async def post(self, *a, **k): raise httpx.ConnectError("offline")

    monkeypatch.setattr(vision_service.httpx, "AsyncClient", BadClient)
    a = await analyze_meal_photo(b"img", "pizza")
    assert a.description == "Pizza slices"


async def test_log_and_summary_upsert(factory):
    async with factory() as s:
        user = await get_or_create_default_user(s)
        a = await analyze_meal_photo(b"x", "nasi lemak")
        when = datetime(2024, 5, 1, 4, 0, tzinfo=timezone.utc)
        m = await log_meal_from_analysis(s, user, a, when)
        assert m.local_date == date(2024, 5, 1)
        r1 = await generate_daily_summary(s, user, date(2024, 5, 1))
        r2 = await generate_daily_summary(s, user, date(2024, 5, 1))
        assert r1.id == r2.id and r1.total_calories_in == 640
        assert r1.summary_text and r1.next_day_recommendation
        empty = await generate_daily_summary(s, user, date(2024, 5, 2))
        assert empty.total_calories_in == 0 and empty.id != r1.id


def test_charts():
    d = [date(2024, 5, 1), date(2024, 5, 2)]
    assert generate_weight_trend_chart(d, [66.0, 65.5], 55.0).startswith(PNG)
    assert generate_calorie_trend_chart(d, [1800, 2000], 1700).startswith(PNG)
    assert generate_weight_trend_chart([], [], 55.0).startswith(PNG)


async def test_endpoints(client):
    r = await client.post("/api/v1/meals/photo?caption=laksa", content=b"imgbytes")
    assert r.status_code == 200 and r.json()["analysis"]["calories"] == 590
    assert (await client.post("/api/v1/meals/photo", content=b"")).status_code == 400
    r = await client.get("/api/v1/summary/daily")
    assert r.status_code == 200
    j = r.json()
    assert j["total_calories_in"] == 590 and j["remaining_calories"] == j["calorie_target"] - 590
    await client.post("/api/v1/weight", json={"weight_kg": 65.0})
    r = await client.get("/api/v1/charts/weight.png")
    assert r.headers["content-type"] == "image/png" and r.content.startswith(PNG)
