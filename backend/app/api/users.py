"""Manajemen pengguna: daftar, tambah, hapus. Admin only.

Dibuat Fase 1 (30 Nov 2026). Pola mengikuti `app.api.alarms` (AdminUser
untuk aksi state-changing) dan `app.api.auth` (hash via hash_password).
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import User, UserRole
from app.schemas import ActionResult, UserCreate, UserListOut
from app.services.auth import AdminUser, hash_password
from app.services.tenant_scope import require_tenant_id
from app.services.tenant_scope import scope as tenant_scope
from app.services.tenant_scope import stamp

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["users"])

DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[UserListOut])
async def list_users(db: DB, admin: AdminUser) -> list[User]:
    """Daftar semua pengguna (tanpa hash password). Admin only."""
    result = await db.execute(tenant_scope(select(User).order_by(User.created_at), User))
    return list(result.scalars().all())


@router.post("", response_model=UserListOut, status_code=status.HTTP_201_CREATED)
async def create_user(payload: UserCreate, db: DB, admin: AdminUser) -> User:
    """Buat pengguna baru. Username unik; password min 8 (divalidasi schema)."""
    existing = await db.execute(tenant_scope(select(User.id).where(User.username == payload.username), User))
    if existing.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username sudah dipakai",
        )
    email = getattr(payload, "email", None)
    if email:
        dup_email = await db.execute(select(User.id).where(User.email == email))
        if dup_email.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email sudah dipakai",
            )
    user_fields = {
        "username": payload.username,
        "email": email,
        "password_hash": hash_password(payload.password),
        "role": UserRole(payload.role),
    }
    new_user = stamp(User(**user_fields))
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)
    logger.info(
        "Pengguna baru dibuat: %s (%s) oleh %s",
        new_user.username,
        new_user.role.value,
        admin.username,
    )
    return new_user


@router.delete("/{user_id}", response_model=ActionResult)
async def delete_user(user_id: uuid.UUID, db: DB, admin: AdminUser) -> ActionResult:
    """Hapus pengguna. Menolak: hapus diri sendiri, hapus admin terakhir."""
    result = await db.execute(tenant_scope(select(User).where(User.id == user_id), User))
    target = result.scalar_one_or_none()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pengguna tidak ditemukan",
        )
    if target.id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tidak bisa menghapus akun sendiri",
        )
    if target.role is UserRole.ADMIN:
        admin_count = await db.scalar(
            tenant_scope(select(func.count()).select_from(User).where(User.role == UserRole.ADMIN), User)
        )
        if (admin_count or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tidak bisa menghapus admin terakhir",
            )
    await db.delete(target)
    await db.commit()
    logger.info("Pengguna dihapus: %s oleh %s", target.username, admin.username)
    return ActionResult(success=True, message=f"Pengguna {target.username} dihapus")
