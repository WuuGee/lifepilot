from __future__ import annotations

from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


def normalize_database_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


def create_engine(url: str | None = None) -> AsyncEngine:
    from sqlalchemy.ext.asyncio import create_async_engine

    norm_url = normalize_database_url(url or settings.DATABASE_URL)
    connect_args = {"statement_cache_size": 0} if "asyncpg" in norm_url else {}
    return create_async_engine(norm_url, pool_pre_ping=True, connect_args=connect_args)


_factory = None


async def get_session():
    global _factory
    if _factory is None:
        _factory = make_session_factory(create_engine())
    async with _factory() as session:
        yield session


def make_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(engine, expire_on_commit=False)
