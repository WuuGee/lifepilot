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


async def test_gemini_model_cascade(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", '  "realkey"  ')
    ok = {"candidates": [{"content": {"parts": [{"text":
        '{"description":"Kopi and eggs","meal_type":"breakfast","calories":320,"protein_g":14,'
        '"carbs_g":20,"fat_g":18,"confidence_score":0.7,"ai_feedback":"nice"}'}]}}]}
    calls = []

    class Resp:
        def __init__(self, url):
            self.url = url
            self.status = 404 if "gemini-2.5-flash" in url else 200

        def raise_for_status(self):
            if self.status >= 400:
                req = httpx.Request("POST", self.url)
                raise httpx.HTTPStatusError("nf", request=req,
                                            response=httpx.Response(404, request=req))

        def json(self):
            return ok

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def post(self, url, json=None, headers=None):
            calls.append((url, headers["x-goog-api-key"]))
            return Resp(url)

    monkeypatch.setattr(vision_service.httpx, "AsyncClient", Client)
    a = await analyze_meal_photo(b"img")
    assert a.description == "Kopi and eggs" and a.calories == 320
    assert "gemini-2.5-flash" in calls[0][0] and "gemini-2.0-flash" in calls[1][0]
    assert len(calls) == 2 and calls[0][1] == "realkey"

    calls.clear()
    t = await vision_service.analyze_meal_text("2 boiled eggs and kopi")
    assert t.calories == 320 and len(calls) == 2

    class AllFail(Client):
        async def post(self, url, json=None, headers=None):
            calls.append((url, None))
            raise httpx.ConnectError("down")

    calls.clear()
    monkeypatch.setattr(vision_service.httpx, "AsyncClient", AllFail)
    f = await vision_service.analyze_meal_text("chicken rice")
    assert f.calories == 600 and len(calls) == 3


def test_detect_image_mime():
    assert vision_service.detect_image_mime(PNG + b"rest") == "image/png"
    assert vision_service.detect_image_mime(b"\xff\xd8\xff\xe0jpeg") == "image/jpeg"
    assert vision_service.detect_image_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert vision_service.detect_image_mime(b"") == "image/jpeg"


async def test_gemma_400_retry_without_generation_config(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "realkey")
    monkeypatch.setattr(vision_service, "GEMINI_MODELS", ["gemini-3.1-flash-lite-preview"])
    ok = {"candidates": [{"content": {"parts": [{"text":
        '{"description":"Nasi lemak","meal_type":"lunch","calories":650,"protein_g":20,'
        '"carbs_g":80,"fat_g":27,"confidence_score":0.6,"ai_feedback":"ok"}'}]}}]}
    bodies = []

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def post(self, url, json=None, headers=None):
            bodies.append(json)
            req = httpx.Request("POST", url)
            if "generationConfig" in json:
                return httpx.Response(400, request=req,
                                      json={"error": {"message": "JSON mode not enabled"}})
            return httpx.Response(200, request=req, json=ok)

    monkeypatch.setattr(vision_service.httpx, "AsyncClient", Client)
    a = await analyze_meal_photo(PNG + b"data")
    assert a.calories == 650 and len(bodies) == 2
    assert "generationConfig" in bodies[0] and "generationConfig" not in bodies[1]
    assert bodies[0]["contents"][0]["parts"][1]["inline_data"]["mime_type"] == "image/png"
    assert vision_service._last_working_model == "gemini-3.1-flash-lite-preview"


async def test_fallback_diag_hint_and_caption_text_retry(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "realkey")
    monkeypatch.setattr(vision_service, "GEMINI_MODELS", ["gemini-x"])
    ok = {"candidates": [{"content": {"parts": [{"text":
        '{"description":"Laksa","meal_type":"lunch","calories":590,"protein_g":22,'
        '"carbs_g":60,"fat_g":29,"confidence_score":0.7,"ai_feedback":"ok"}'}]}}]}

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def get(self, url, headers=None):
            return httpx.Response(403, request=httpx.Request("GET", url))

        async def post(self, url, json=None, headers=None):
            req = httpx.Request("POST", url)
            if "inline_data" in str(json):
                return httpx.Response(400, request=req,
                                      json={"error": {"message": "image not supported"}})
            return httpx.Response(200, request=req, json=ok)

    monkeypatch.setattr(vision_service, "_discovered_models", None)
    monkeypatch.setattr(vision_service.httpx, "AsyncClient", Client)
    a = await analyze_meal_photo(b"\xff\xd8img", "laksa")
    assert a.calories == 590 and a.ai_feedback == "ok"

    b = await analyze_meal_photo(b"\xff\xd8img", None)
    assert "[Diag: gemini-x: HTTP 400 (image not supported)]" in b.ai_feedback


async def test_ai_status_endpoint(client, monkeypatch):
    r = await client.get("/api/v1/ai-status")
    assert r.status_code == 200
    j = r.json()
    assert "Key status: MISSING / PLACEHOLDER" in j["report"]
    assert "last_error" in j and "last_working_model" in j

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AIzaFAKEKEY1234567890")
    ok = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def get(self, url, headers=None):
            return httpx.Response(200, request=httpx.Request("GET", url), json={"models": [
                {"name": "models/gemma-3-27b-it",
                 "supportedGenerationMethods": ["generateContent"]}]})

        async def post(self, url, json=None, headers=None):
            req = httpx.Request("POST", url)
            if "gemini-2.5-flash" in url:
                return httpx.Response(429, request=req, json={"error": {"message": "quota"}})
            return httpx.Response(200, request=req, json=ok)

    monkeypatch.setattr(vision_service.httpx, "AsyncClient", Client)
    r = await client.get("/api/v1/ai-status")
    j = r.json()
    assert "Configured (AIza...7890, len=21)" in j["report"]
    assert "gemma-3-27b-it" in j["report"]
    assert "Working model: gemini-2.0-flash" in j["report"]
    assert j["last_working_model"] == "gemini-2.0-flash"
    assert "gemini-2.5-flash: HTTP 429 (quota)" in j["last_error"]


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
