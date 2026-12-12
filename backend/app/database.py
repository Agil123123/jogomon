"""Engine async + session factory. Semua akses DB lewat AsyncSession."""

from __future__ import annotations

import contextvars
import logging
import uuid
from collections.abc import AsyncGenerator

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
# Context tenant per request (SaaS Tahap B langkah 2, 12 Des 2026)
#
# Diisi HANYA dari user terautentikasi (dependency get_current_user /
# handshake WebSocket), tidak pernah dari header/body client. Setiap
# transaksi DB yang dimulai saat context terisi menjalankan
# SET LOCAL app.tenant_id supaya policy RLS mengisolasi baris tenant itu.
# Context kosong (request publik, poller, job background) = policy longgar
# tahap ini: semua baris terlihat. Pengetatan menyusul langkah 3-4.
# ---------------------------------------------------------------------------

_tenant_context: contextvars.ContextVar[uuid.UUID | None] = contextvars.ContextVar(
    "pantau_tenant_id", default=None
)


def set_tenant_context(tenant_id: uuid.UUID | None) -> contextvars.Token:
    """Pasang tenant aktif untuk task/request ini; kembalikan token reset."""
    return _tenant_context.set(tenant_id)


def reset_tenant_context(token: contextvars.Token) -> None:
    _tenant_context.reset(token)


def get_tenant_context() -> uuid.UUID | None:
    return _tenant_context.get()


async def apply_tenant_context(db: AsyncSession) -> None:
    """Terapkan context ke transaksi yang SEDANG berjalan di sesi ini.

    Event after_begin di bawah hanya menangkap transaksi berikutnya;
    lookup user saat autentikasi sudah membuka transaksi, jadi sesudah
    context dipasang kita set juga transaksi berjalan ini secara eksplisit.
    """
    tenant_id = _tenant_context.get()
    if tenant_id is None:
        return
    if db.bind is not None and db.bind.dialect.name != "postgresql":
        return
    await db.execute(
        sa.text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )
    # Superuser bypass RLS walau FORCE; turun ke role aplikasi
    # non-superuser (dibuat migrasi RLS) supaya policy menegakkan.
    # Instalasi fresh create_all belum punya role ini -> lewati.
    await db.execute(
        sa.text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'pantau_app') THEN "
            "EXECUTE 'SET LOCAL ROLE pantau_app'; "
            "END IF; END $$"
        )
    )


@event.listens_for(Session, "after_begin")
def _set_tenant_on_begin(session, transaction, connection) -> None:
    """SET LOCAL app.tenant_id di awal tiap transaksi (termasuk sesudah
    commit di tengah request, karena SET LOCAL gugur saat commit)."""
    tenant_id = _tenant_context.get()
    if tenant_id is None:
        return
    if connection.dialect.name != "postgresql":
        return
    connection.exec_driver_sql(
        "SELECT set_config('app.tenant_id', $1, true)", (str(tenant_id),)
    )
    connection.exec_driver_sql(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'pantau_app') THEN "
        "EXECUTE 'SET LOCAL ROLE pantau_app'; "
        "END IF; END $$"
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
