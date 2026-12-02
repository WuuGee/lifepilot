import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DailySummary, User
from app.services.chart_service import generate_weight_trend_chart
from app.services.coach_service import generate_daily_summary
from app.db.models import WeightLog

logger = logging.getLogger(__name__)


def _parse_hhmm(value: str) -> tuple[int, int]:
    h, m = value.split(":")
    return int(h), int(m)


async def check_and_dispatch_eod_summaries(session: AsyncSession,
                                           now_utc: datetime | None = None,
                                           send_callback=None) -> list[int]:
    """Send EOD summaries to users whose local time has passed eod_summary_time.

    send_callback(user, summary, chart_png) is awaited. Returns notified user ids.
    """
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    users = (await session.execute(select(User).order_by(User.id))).scalars().all()
    sent: list[int] = []
    for user in users:
        try:
            local = now.astimezone(ZoneInfo(user.timezone))
            h, m = _parse_hhmm(user.eod_summary_time)
        except Exception:
            logger.warning("Bad timezone/eod time for user %s", user.id)
            continue
        if (local.hour, local.minute) < (h, m):
            continue
        d = local.date()
        done = (await session.execute(select(DailySummary).where(
            DailySummary.user_id == user.id, DailySummary.local_date == d,
            DailySummary.sent_to_telegram.is_(True)))).scalars().first()
        if done is not None:
            continue
        summary = await generate_daily_summary(session, user, d)
        ws = (await session.execute(select(WeightLog).where(WeightLog.user_id == user.id)
                                    .order_by(WeightLog.logged_at_utc, WeightLog.id))
              ).scalars().all()
        png = generate_weight_trend_chart([w.local_date for w in ws],
                                          [w.weight_kg for w in ws], user.goal_weight_kg)
        if send_callback is not None:
            await send_callback(user, summary, png)
        summary.sent_to_telegram = True
        await session.commit()
        sent.append(user.id)
    return sent


async def run_scheduler(session_factory, send_callback, interval_seconds: int = 60) -> None:
    while True:
        try:
            async with session_factory() as session:
                await check_and_dispatch_eod_summaries(session, send_callback=send_callback)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("EOD scheduler error")
        await asyncio.sleep(interval_seconds)
