from datetime import date, datetime, timezone

import httpx
import pytest

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db.models import Base
from app.db.session import get_session, make_session_factory
from app.main import app

H = {"X-API-Key": "secret"}


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "HEALTHPILOT_INGEST_KEY", "secret")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = make_session_factory(engine)

    async def override():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_session] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    await engine.dispose()


def _payload(**kw):
    d = {"local_date": "2024-05-01", "steps": 1000, "active_energy_kcal": 200,
         "phone_timezone": "Asia/Singapore"}
    d.update(kw)
    return d


async def test_health(client):
    r = await client.get("/api/v1/health")
    assert r.json() == {"status": "ok", "service": "HealthPilot"}


async def test_auth(client):
    r = await client.post("/api/v1/apple-health/ingest", json=_payload(),
                          headers={"X-API-Key": "bad"})
    assert r.status_code == 401
    r = await client.post("/api/v1/apple-health/ingest", json=_payload())
    assert r.status_code == 401
    r = await client.post("/api/v1/apple-health/ingest", json=_payload(), headers=H)
    assert r.status_code == 200


async def test_timezone_travel(client):
    r = await client.post("/api/v1/apple-health/ingest", json=_payload(), headers=H)
    assert r.json()["active_timezone"] == "Asia/Singapore"
    r = await client.post("/api/v1/apple-health/ingest",
                          json=_payload(local_date="2024-05-02", phone_timezone="Asia/Tokyo"),
                          headers=H)
    assert r.json()["active_timezone"] == "Asia/Tokyo"
    r = await client.post("/api/v1/apple-health/ingest",
                          json=_payload(phone_timezone="Not/AZone"), headers=H)
    assert r.json()["active_timezone"] == "Asia/Tokyo"


async def test_idempotent_upsert(client):
    await client.post("/api/v1/apple-health/ingest", json=_payload(steps=100), headers=H)
    r = await client.post("/api/v1/apple-health/ingest", json=_payload(steps=5000), headers=H)
    assert r.json()["steps"] == 5000
    from app.db.models import AppleHealthMetric
    from sqlalchemy import select
    s = [x async for x in app.dependency_overrides[get_session]()][0]
    rows = (await s.execute(select(AppleHealthMetric))).scalars().all()
    assert len(rows) == 1


async def test_weight_and_progress(client):
    r = await client.post("/api/v1/apple-health/ingest", json=_payload(weight_kg=65.0),
                          headers=H)
    assert r.json()["current_weight_kg"] == 65.0
    r = await client.post("/api/v1/weight", json={"weight_kg": 63.0})
    j = r.json()
    assert j["current_weight_kg"] == 63.0
    assert j["delta_to_goal_kg"] == 8.0
    assert j["moving_avg_7d"] == 64.0
    r = await client.get("/api/v1/users/me/progress")
    j = r.json()
    assert j["bmi"] == 24.0
    assert len(j["weight_history"]) == 2
    assert j["user"]["current_weight_kg"] == 63.0
