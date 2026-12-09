from collections.abc import AsyncGenerator

from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Base class untuk seluruh model ORM Telisik."""


def build_engine() -> AsyncEngine:
    settings = get_settings()
    connect_args: dict = {}
    engine_kwargs: dict = {
        "echo": settings.app_env == "development",
        "pool_pre_ping": not settings.db_use_pgbouncer,
    }

    # Supabase Transaction Pooler (PgBouncer port 6543) tidak mendukung prepared statements
    # dan sudah mengelola connection pooling sendiri sehingga NullPool optimal untuk serverless.
    if settings.db_use_pgbouncer:
        connect_args["statement_cache_size"] = 0
        engine_kwargs["poolclass"] = pool.NullPool

    return create_async_engine(
        settings.async_database_url,
        connect_args=connect_args,
        **engine_kwargs,
    )


engine = build_engine()
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def dispose_engine() -> None:
    await engine.dispose()


async def check_database_connection() -> tuple[bool, str | None]:
    """Ping ringan ke PostgreSQL untuk endpoint /api/health."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
