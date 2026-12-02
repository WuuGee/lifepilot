import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.bot.telegram_bot import TelegramBot, is_placeholder_token
from app.config import settings
from app.db.models import Base
from app.db.session import create_engine, make_session_factory
from app.services.scheduler_service import run_scheduler

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    tasks: list[asyncio.Task] = []
    engine = None
    if not is_placeholder_token(settings.TELEGRAM_BOT_TOKEN):
        engine = create_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = make_session_factory(engine)
        bot = TelegramBot(settings.TELEGRAM_BOT_TOKEN, factory)
        tasks.append(asyncio.create_task(bot.run_polling()))
        tasks.append(asyncio.create_task(run_scheduler(factory, bot.send_eod)))
        logger.info("Telegram polling and EOD scheduler started")
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        if engine is not None:
            await engine.dispose()


app = FastAPI(title="HealthPilot", lifespan=lifespan)
app.include_router(router)
