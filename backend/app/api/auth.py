"""Endpoint autentikasi: login, current user.

Seed admin dijalankan otomatis di lifespan (`app.main`), bukan lewat HTTP —
endpoint publik untuk bikin admin = lubang privilege escalation.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.config import settings
from app.schemas import ChangePasswordRequest, LoginRequest, UserOut
from app.services.auth import (
    AUTH_COOKIE_NAME,
    CurrentUser,
    authenticate_user,
    create_access_token,
    get_impersonated_by,
    hash_password,
    verify_password,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

DB = Annotated[AsyncSession, Depends(get_db)]


# JM-06/07: cookie sesi. HttpOnly (JS tidak bisa baca -> XSS tidak bisa curi
# token), Secure mengikuti settings.cookie_secure (True = hanya HTTPS;
# False untuk instalasi HTTP — kalau True di HTTP, browser menolak cookie
# dan login gagal diam-diam), SameSite=Lax (anti-CSRF: tidak dikirim di
# cross-site POST). Masa berlaku = masa berlaku JWT (12 jam).
def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )


@router.post("/login", response_model=UserOut)
async def login(payload: LoginRequest, db: DB, response: Response) -> UserOut:
    """Tukar username/password dengan JWT.

    Pesan error sengaja seragam untuk user tidak ada / password salah / user
    non-aktif supaya tidak membocorkan username mana yang valid.
    """
    user = await authenticate_user(db, payload.username, payload.password)
    if user is None:
        logger.info("Login gagal untuk username=%s", payload.username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Username atau password salah",
            headers={"WWW-Authenticate": "Bearer"},
        )

    logger.info("Login sukses: %s (%s)", user.username, user.role.value)
    # Token TIDAK dikembalikan di body JSON — hanya di httpOnly cookie,
    # supaya JavaScript (termasuk XSS) tidak pernah melihat tokennya.
    _set_auth_cookie(response, create_access_token(user))
    return UserOut.model_validate(user)


@router.post("/logout")
async def logout(response: Response) -> dict:
    """Hapus cookie sesi (logout)."""
    response.delete_cookie(
        key=AUTH_COOKIE_NAME, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
    return {"success": True, "message": "Logout berhasil"}


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest, db: DB, response: Response, user: CurrentUser
) -> dict:
    """Ganti password akun yang sedang login.

    Verifikasi password lama dulu, lalu simpan hash password baru.
    Cookie sesi dihapus supaya pengguna login ulang dengan password baru
    (token JWT lama yang masih berlaku ikut tidak terpakai di browser ini).
    """
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password saat ini salah",
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password baru harus berbeda dari password saat ini",
        )
    user.password_hash = hash_password(payload.new_password)
    await db.commit()
    logger.info("Password diubah untuk username=%s", user.username)
    response.delete_cookie(
        key=AUTH_COOKIE_NAME, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
    return {"success": True, "message": "Password berhasil diubah"}


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    """Identitas pemegang token. Dipakai frontend untuk rehydrate sesi.

    impersonated_by terisi bila sesi ini token login-as support
    (langkah 6) — frontend menampilkan banner impersonasi.
    """
    out = UserOut.model_validate(user)
    out.impersonated_by = get_impersonated_by()
    return out
