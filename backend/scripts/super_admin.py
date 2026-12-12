"""Promosi/cabut super_admin — HANYA dari server (langkah 6).

Super-admin tidak pernah dibuat lewat API publik/signup. Operator
platform mempromosikan user existing (biasanya admin instalasi SaaS)
langsung di server:

    # Docker (di dalam container backend / host dengan compose):
    docker compose exec backend python scripts/super_admin.py promote --email anda@isp.id
    docker compose exec backend python scripts/super_admin.py revoke  --email anda@isp.id
    docker compose exec backend python scripts/super_admin.py list

    # systemd (produksi Joglonet — JANGAN promosikan admin Joglonet
    # kecuali memang mau menjadikannya operator platform):
    cd /opt/jogomon/backend && sudo -u jogomon .venv/bin/python scripts/super_admin.py promote --username admin

Identitas dicari by --email (unik global) atau --username (harus unik
lintas tenant; ambigu = ditolak). Promosi/cabut dicatat ke
super_admin_audit dengan actor "cli".
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select  # noqa: E402

from app.database import apply_tenant_context, async_session, bypass_rls_context  # noqa: E402
from app.models import SuperAdminAudit, User, UserRole  # noqa: E402


async def _find(db, email: str | None, username: str | None) -> User:
    if email:
        rows = (await db.execute(select(User).where(User.email == email.strip().lower()))).scalars().all()
    else:
        rows = (await db.execute(select(User).where(User.username == username))).scalars().all()
    if not rows:
        raise SystemExit("User tidak ditemukan")
    if len(rows) > 1:
        raise SystemExit("Username ambigu di >1 tenant — pakai --email")
    return rows[0]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["promote", "revoke", "list"])
    parser.add_argument("--email")
    parser.add_argument("--username")
    parser.add_argument("--set-email", help="pasang email login untuk user ini (wajib supaya super_admin tetap bisa login saat username ambigu antar tenant)")
    args = parser.parse_args()

    async with async_session() as db:
        with bypass_rls_context():
            await apply_tenant_context(db)
            if args.action == "list":
                rows = (
                    await db.execute(
                        select(User).where(User.role == UserRole.SUPER_ADMIN)
                    )
                ).scalars().all()
                for u in rows:
                    print(f"{u.username} <{u.email or '-'}> tenant={u.tenant_id}")
                print(f"total super_admin: {len(rows)}")
                return
            if not args.email and not args.username:
                raise SystemExit("Butuh --email atau --username")
            user = await _find(db, args.email, args.username)
            if args.set_email:
                user.email = args.set_email.strip().lower()
            if args.action == "promote":
                user.role = UserRole.SUPER_ADMIN
                action = "cli.promote_super_admin"
            else:
                user.role = UserRole.ADMIN
                action = "cli.revoke_super_admin"
            db.add(
                SuperAdminAudit(
                    actor_user_id=None,
                    actor_email="cli",
                    tenant_id=user.tenant_id,
                    action=action,
                    detail={"user_id": str(user.id), "username": user.username,
                            "email": user.email},
                )
            )
            await db.commit()
            print(f"{action}: {user.username} <{user.email or '-'}> role={user.role.value}")
            if args.action == "promote" and not user.email:
                print("PERINGATAN: user belum punya email. Begitu ada tenant lain "
                      "dengan username sama, login username ditolak (ambigu). "
                      "Pasang email: promote --username X --set-email anda@isp.id")


if __name__ == "__main__":
    asyncio.run(main())
