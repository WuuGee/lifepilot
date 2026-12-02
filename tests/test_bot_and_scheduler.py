from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from app.bot.telegram_bot import TelegramBot
from app.config import settings
from app.db.models import Base, DailySummary, MealLog, User, WeightLog
from app.db.session import make_session_factory
from app.services.scheduler_service import check_and_dispatch_eod_summaries

PNG = b"\x89PNG"


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_session_factory(engine)
    await engine.dispose()


class FakeBot(TelegramBot):
    def __init__(self, factory):
        super().__init__("tok", factory)
        self.messages, self.photos = [], []

    async def send_message(self, chat_id, text):
        self.messages.append(text)

    async def send_photo(self, chat_id, png, caption=""):
        self.photos.append(png)

    async def download_photo(self, file_id):
        return b"jpegbytes"


def upd(text=None, photo=False, caption=None):
    m = {"chat": {"id": 42}}
    if text:
        m["text"] = text
    if photo:
        m["photo"] = [{"file_id": "a"}, {"file_id": "b"}]
        m["caption"] = caption
    return {"update_id": 1, "message": m}


async def test_bot_commands(factory, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "ALLOWED_TELEGRAM_CHAT_IDS", "")
    bot = FakeBot(factory)

    await bot.handle_update(upd("/start"))
    assert "Low Qian Tong" in bot.messages[-1]
    assert "66.0kg" in bot.messages[-1] and "55.0kg" in bot.messages[-1]
    assert "Asia/Singapore" in bot.messages[-1]

    await bot.handle_update(upd("/weight 65.3"))
    assert "65.3" in bot.messages[-1] and "10.3kg to go" in bot.messages[-1]
    assert "moving average" in bot.messages[-1]
    await bot.handle_update(upd("/weight abc"))
    assert "Usage" in bot.messages[-1]

    await bot.handle_update(upd("/timezone America/New_York"))
    assert "America/New_York" in bot.messages[-1]
    await bot.handle_update(upd("/timezone Nope/Zone"))
    assert "Usage" in bot.messages[-1]

    await bot.handle_update(upd(photo=True, caption="chicken rice"))
    assert "600 kcal" in bot.messages[-1] and "Remaining today" in bot.messages[-1]

    await bot.handle_update(upd("/summary"))
    assert "Daily summary" in bot.messages[-1] and "Tomorrow" in bot.messages[-1]

    await bot.handle_update(upd("/trends"))
    assert bot.photos and bot.photos[0].startswith(PNG)

    async with factory() as s:
        u = (await s.execute(select(User))).scalars().one()
        assert u.telegram_chat_id == 42 and u.timezone == "America/New_York"
        assert len((await s.execute(select(MealLog))).scalars().all()) == 1
        assert len((await s.execute(select(WeightLog))).scalars().all()) == 1


async def test_bot_rejects_unauthorised(factory, monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_TELEGRAM_CHAT_IDS", "1,2")
    bot = FakeBot(factory)
    await bot.handle_update(upd("/start"))
    assert "not authorised" in bot.messages[-1]
    async with factory() as s:
        assert (await s.execute(select(User))).scalars().first() is None


async def test_eod_scheduler_multi_timezone(factory):
    async with factory() as s:
        s.add_all([
            User(name="SG", timezone="Asia/Singapore", eod_summary_time="21:30"),
            User(name="NY", timezone="America/New_York", eod_summary_time="21:30"),
            User(name="LA", timezone="America/Los_Angeles", eod_summary_time="21:30"),
        ])
        await s.commit()

    calls = []

    async def cb(user, summary, png):
        calls.append(user.name)
        assert png.startswith(PNG)

    # 14:00 UTC = 22:00 SGT (due), 10:00 NY, 07:00 LA
    t1 = datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc)
    async with factory() as s:
        ids = await check_and_dispatch_eod_summaries(s, t1, cb)
    assert calls == ["SG"] and len(ids) == 1

    # same time again: deduplicated
    async with factory() as s:
        assert await check_and_dispatch_eod_summaries(s, t1, cb) == []

    # 02:45 UTC next day = 21:45 NY (Jan 14 local), 18:45 LA, 10:45 SGT next day (not due)
    t2 = datetime(2025, 1, 16, 2, 45, tzinfo=timezone.utc)
    async with factory() as s:
        await check_and_dispatch_eod_summaries(s, t2, cb)
    assert calls == ["SG", "NY"]

    # 05:45 UTC = 21:45 LA same local day
    t3 = datetime(2025, 1, 16, 5, 45, tzinfo=timezone.utc)
    async with factory() as s:
        await check_and_dispatch_eod_summaries(s, t3, cb)
    assert "LA" in calls and calls.count("NY") == 1

    async with factory() as s:
        rows = (await s.execute(select(DailySummary).where(
            DailySummary.sent_to_telegram.is_(True)))).scalars().all()
        assert len(rows) == 3
