"""Engine async + session factory. Semua akses DB lewat AsyncSession."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative untuk seluruh model."""


engine = create_async_engine(
    settings.database_url,
    echo=settings.db_echo,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    # Avoid asyncpg ping from the synchronous pool checkout path.
    pool_pre_ping=False,
    pool_recycle=1800,
    # Batas keras per-statement di semua sesi (kolektor + API): 60 dtk.
    # Statement normal dalam satu siklus (upsert per ONU/PON, commit)
    # selesai dalam milidetik-detik; satu-satunya statement yang pernah
    # berjalan lama adalah DELETE cascade prune missing-PON (29+ menit,
    # 26 Nov 2026) yang membekukan loop polling. 60 dtk memberi headroom
    # ~60x dari normal tapi membatasi statement nyangkut apa pun di masa
    # depan jadi maksimal 1 menit — statement yang melampaui batas
    # dibatalkan Postgres dan error-nya ditangkap per-OLT oleh worker.
    connect_args={
        "server_settings": {"statement_timeout": "60s"},
        **({"ssl": False} if "@localhost:" in settings.database_url or "@127.0.0.1:" in settings.database_url else {}),
    },
)

async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency FastAPI — satu session per request, rollback kalau error."""
    async with async_session() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Siapkan schema database.

    Kalau tabel `alembic_version` sudah ada (prod), asumsikan migration sudah
    dijalankan manual (`alembic upgrade head`) — jangan sentuh schema.
    Kalau belum ada (dev / fresh setup), fallback ke `create_all` supaya
    local development tetap zero-config.
    """
    from app import models  # noqa: F401  — pastikan semua model ter-register

    async with engine.begin() as conn:
        result = await conn.execute(
            sa.text(
                "SELECT EXISTS ("
                "  SELECT FROM information_schema.tables "
                "  WHERE table_name = 'users'"
                ")"
            )
        )
        if result.scalar():
            logger.info("Schema tersedia — create_all dilewati")
            return

        await conn.run_sync(Base.metadata.create_all)
        logger.info("Schema database siap (create_all)")


async def close_db() -> None:
    await engine.dispose()
    logger.info("Connection pool database ditutup")
