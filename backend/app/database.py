"""Engine async + session factory. Semua akses DB lewat AsyncSession."""

from __future__ import annotations

import contextvars
import logging
import uuid
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session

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

# ---------------------------------------------------------------------------
# Context tenant + bypass RLS internal (SaaS Tahap B langkah 2+4)
#
# Context tenant diisi HANYA dari user terautentikasi (request/WebSocket)
# atau dari iterasi job background per tenant — tidak pernah dari
# header/body client. Setiap transaksi DB menjalankan SET LOCAL
# app.tenant_id + app.bypass_rls supaya policy RLS ketat (langkah 4)
# mengisolasi baris tenant itu. Tanpa context dan tanpa bypass = tidak
# lihat apa-apa (fail-closed).
#
# Bypass HANYA untuk jalur internal tepercaya yang memang harus lintas
# tenant sebelum tenant diketahui: lookup login, seed, daftar tenant
# untuk scheduler. Bypass adalah contextvar proses ini — client tidak
# punya cara memasangnya (tidak ada header/parameter yang membacanya).
# ---------------------------------------------------------------------------

_tenant_context: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "pantau_tenant_id", default=None
)
_bypass_context: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "pantau_bypass_rls", default=False
)


def set_tenant_context(tenant_id: uuid.UUID | None) -> contextvars.Token:
    """Pasang tenant aktif untuk task/request ini; kembalikan token reset."""
    return _tenant_context.set(tenant_id)


def reset_tenant_context(token: contextvars.Token) -> None:
    _tenant_context.reset(token)


def get_tenant_context() -> uuid.UUID | None:
    return _tenant_context.get()


def set_bypass_context(enabled: bool) -> contextvars.Token:
    return _bypass_context.set(enabled)


def reset_bypass_context(token: contextvars.Token) -> None:
    _bypass_context.reset(token)


def get_bypass_context() -> bool:
    return _bypass_context.get()


@contextmanager
def tenant_context(tenant_id: uuid.UUID | None) -> Iterator[None]:
    """Pasang context tenant selama blok ini (job per tenant)."""
    token = _tenant_context.set(tenant_id)
    try:
        yield
    finally:
        _tenant_context.reset(token)


@contextmanager
def bypass_rls_context() -> Iterator[None]:
    """Bypass RLS internal selama blok ini. HANYA kode internal tepercaya."""
    token = _bypass_context.set(True)
    try:
        yield
    finally:
        _bypass_context.reset(token)


_ROLE_SQL = (
    "DO $$ BEGIN "
    "IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'pantau_app') THEN "
    "EXECUTE 'SET LOCAL ROLE pantau_app'; "
    "END IF; END $$"
)


async def apply_tenant_context(db: AsyncSession) -> None:
    """Terapkan context (tenant + bypass) ke transaksi yang SEDANG berjalan.

    Event after_begin hanya menangkap transaksi berikutnya; lookup user
    saat autentikasi sudah membuka transaksi, jadi sesudah context
    dipasang/diubah kita set juga transaksi berjalan ini secara eksplisit.
    Superuser bypass RLS walau FORCE, jadi turun ke role pantau_app
    non-superuser (dibuat migrasi RLS) bila role itu ada.
    """
    bind = getattr(db, "bind", None)
    if bind is None or bind.dialect.name != "postgresql":
        return
    tenant_id = _tenant_context.get()
    await db.execute(sa.text(_ROLE_SQL))
    await db.execute(
        sa.text(
            "SELECT set_config('app.tenant_id', :tid, true), "
            "set_config('app.bypass_rls', :bypass, true)"
        ),
        {
            "tid": str(tenant_id) if tenant_id else "",
            "bypass": "on" if _bypass_context.get() else "off",
        },
    )


@event.listens_for(Session, "after_begin")
def _set_tenant_on_begin(session, transaction, connection) -> None:
    """SET LOCAL app.tenant_id/app.bypass_rls + role di awal tiap transaksi
    (termasuk sesudah commit di tengah request/job, karena SET LOCAL
    gugur saat commit). Selalu dipasang — tanpa context nilainya kosong/
    off dan policy ketat fail-closed."""
    if connection.dialect.name != "postgresql":
        return
    tenant_id = _tenant_context.get()
    connection.exec_driver_sql(_ROLE_SQL)
    connection.exec_driver_sql(
        "SELECT set_config('app.tenant_id', $1, true), "
        "set_config('app.bypass_rls', $2, true)",
        (
            str(tenant_id) if tenant_id else "",
            "on" if _bypass_context.get() else "off",
        ),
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
