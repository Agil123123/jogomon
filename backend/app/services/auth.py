"""Autentikasi: hash password, JWT, dependency current-user, seed admin."""

from __future__ import annotations

import contextvars
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import (
    apply_tenant_context,
    bypass_rls_context,
    get_db,
    set_tenant_context,
)
from app.models import DEFAULT_TENANT_ID, User, UserRole
from app.services.tenancy import seed_tenancy

logger = logging.getLogger(__name__)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# auto_error=False supaya bisa balikin 401 dengan pesan sendiri, bukan 403 default.
bearer_scheme = HTTPBearer(auto_error=False)

# Nama cookie sesi (JM-06/07). JWT disimpan di httpOnly cookie, BUKAN localStorage.
AUTH_COOKIE_NAME = "jm_token"


# Klaim impersonasi token saat ini (langkah 6): email/id super_admin yang
# membuat token login-as, None untuk sesi normal. Diisi get_current_user
# dari JWT yang sudah terverifikasi tanda tangannya.
_impersonated_by: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "impersonated_by", default=None
)


def get_impersonated_by() -> str | None:
    return _impersonated_by.get()


CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Kredensial tidak valid atau token kedaluwarsa",
    headers={"WWW-Authenticate": "Bearer"},
)


# --------------------------------------------------------------------------
# Password
# --------------------------------------------------------------------------


def hash_password(password: str) -> str:
    # bcrypt cuma memakai 72 byte pertama; potong eksplisit supaya passlib
    # tidak melempar error untuk passphrase panjang.
    return pwd_context.hash(password[:72])


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(plain[:72], hashed)
    except ValueError:
        # Hash rusak / format tidak dikenal — perlakukan sebagai gagal login.
        logger.warning("Hash password tidak valid di DB")
        return False


# --------------------------------------------------------------------------
# JWT
# --------------------------------------------------------------------------


def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role.value,
        # SaaS Tahap B langkah 2: tenant pemilik user. Token lama tanpa
        # klaim ini tetap diterima — tenant diambil dari baris user di DB.
        "tenant_id": str(user.tenant_id or DEFAULT_TENANT_ID),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def create_impersonation_token(target: User, actor: User) -> str:
    """Token login-as support: umur maks 15 menit, klaim impersonated_by.

    Subjeknya admin tenant target (role admin), jadi token ini secara
    struktural tidak bisa mengakses /api/super-admin/* (butuh role
    super_admin di baris user DB). Pembuatan token diaudit pemanggil.
    """
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(target.id),
        "username": target.username,
        "role": target.role.value,
        "tenant_id": str(target.tenant_id or DEFAULT_TENANT_ID),
        "impersonated_by": actor.email or actor.username,
        "impersonator_id": str(actor.id),
        "iat": now,
        "exp": now + timedelta(minutes=15),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    except JWTError as exc:
        raise CREDENTIALS_ERROR from exc


# --------------------------------------------------------------------------
# Lookup
# --------------------------------------------------------------------------


async def authenticate_user(db: AsyncSession, username: str, password: str) -> User | None:
    # Login SaaS pakai email (unik global); username tetap diterima untuk
    # self-hosted. Username sama di >1 tenant ambigu -> tolak fail-closed.
    ident = username.strip()
    # Lookup sebelum tenant diketahui: bypass internal eksplisit
    # (policy RLS ketat langkah 4; tanpa ini login tidak melihat user).
    with bypass_rls_context():
        await apply_tenant_context(db)
        if "@" in ident:
            result = await db.execute(select(User).where(User.email == ident))
        else:
            result = await db.execute(select(User).where(User.username == ident))
        users = list(result.scalars().all())
    user = users[0] if len(users) == 1 else None
    if user is None or not user.is_active:
        # Tetap jalankan verify pada dummy hash supaya waktu respons untuk
        # username yang tidak ada mirip dengan yang ada (mitigasi user enumeration).
        pwd_context.dummy_verify()
        return None
    if not verify_password(password, user.password_hash):
        return None
    # Sesudah identitas terbukti: context tenant user untuk tulis
    # last_login (dan request berikutnya memasang context-nya sendiri).
    set_tenant_context(user.tenant_id or DEFAULT_TENANT_ID)
    await apply_tenant_context(db)
    user.last_login = datetime.now(timezone.utc)
    await db.commit()
    return user


async def get_user_by_token(db: AsyncSession, token: str) -> User:
    """Resolve token → User. Dipakai dependency HTTP maupun handshake WebSocket."""
    payload = decode_token(token)
    raw_id = payload.get("sub")
    if not raw_id:
        raise CREDENTIALS_ERROR
    try:
        user_id = uuid.UUID(raw_id)
    except ValueError as exc:
        raise CREDENTIALS_ERROR from exc

    with bypass_rls_context():
        await apply_tenant_context(db)
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise CREDENTIALS_ERROR
    return user


# --------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    # JM-06/07: token dari header Authorization (kompat lama) ATAU dari
    # httpOnly cookie (cara baru). Cookie dipakai kalau header tidak ada.
    token = credentials.credentials if credentials and credentials.credentials else None
    if not token:
        token = request.cookies.get(AUTH_COOKIE_NAME)
    if not token:
        raise CREDENTIALS_ERROR
    user = await get_user_by_token(db, token)
    payload = decode_token(token)
    impersonated_by = payload.get("impersonated_by")
    _impersonated_by.set(str(impersonated_by) if impersonated_by else None)
    # Context tenant SELALU dari baris user di DB (sumber kebenaran),
    # bukan dari klaim token apalagi header/body client. Klaim tenant_id
    # di JWT hanya petunjuk; kalau user pindah tenant, DB yang menang.
    set_tenant_context(user.tenant_id or DEFAULT_TENANT_ID)
    await apply_tenant_context(db)
    return user


async def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    # Super-admin adalah operator platform: kemampuan admin tenant
    # bawaan/platform termasuk di dalamnya.
    if user.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Butuh role admin untuk aksi ini",
        )
    return user


async def require_super_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    # Token impersonasi subjeknya admin tenant target, jadi role DB-nya
    # bukan super_admin; cek impersonated_by adalah lapis kedua.
    if user.role is not UserRole.SUPER_ADMIN or get_impersonated_by():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Butuh role super admin untuk aksi ini",
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
SuperAdminUser = Annotated[User, Depends(require_super_admin)]


# --------------------------------------------------------------------------
# Seed
# --------------------------------------------------------------------------


async def seed_admin(db: AsyncSession) -> None:
    """Bikin admin awal kalau tabel users masih kosong.

    Password diambil dari SEED_ADMIN_PASSWORD. Kalau tidak diset, digenerate
    random dan dicetak ke log sekali — tidak pernah memakai default yang bisa
    ditebak.
    """
    # Plans + tenant bawaan harus ada sebelum user pertama dibuat
    # (FK users.tenant_id). Idempoten, jalan juga di DB lama.
    with bypass_rls_context():
        await apply_tenant_context(db)
        await seed_tenancy(db)
        existing = await db.execute(select(User.id).limit(1))
    if existing.first() is not None:
        return

    password = settings.seed_admin_password
    generated = False
    if not password:
        password = secrets.token_urlsafe(12)
        generated = True

    admin = User(
        tenant_id=DEFAULT_TENANT_ID,
        username=settings.seed_admin_username,
        password_hash=hash_password(password),
        role=UserRole.ADMIN,
    )
    # Insert admin awal di bawah bypass internal (belum ada user
    # terautentikasi yang bisa memberi context tenant).
    with bypass_rls_context():
        await apply_tenant_context(db)
        db.add(admin)
        await db.commit()

    if generated:
        logger.warning(
            "Admin awal dibuat: username=%s password=%s "
            "(simpan sekarang, tidak akan ditampilkan lagi)",
            settings.seed_admin_username,
            password,
        )
    else:
        logger.info("Admin awal dibuat: username=%s (password dari .env)", admin.username)
