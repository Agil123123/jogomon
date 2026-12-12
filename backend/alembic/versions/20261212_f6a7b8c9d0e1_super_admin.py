"""SaaS Tahap B langkah 6: super_admin_audit + role super_admin.

Revision ID: f6a7b8c9d0e1
Revises: 20261212_e5f6a7b8c9d0
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261212_f6a7b8c9d0e1"
down_revision = "20261212_e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "super_admin_audit",
        sa.Column("id", postgresql.UUID(as_uuid=True),
                  server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_super_admin_audit_created_at", "super_admin_audit", ["created_at"])
    op.create_index(
        "ix_super_admin_audit_tenant_created", "super_admin_audit",
        ["tenant_id", "created_at"],
    )
    # Kolom role lahir VARCHAR(6) (nilai terpanjang lama "viewer");
    # "super_admin" butuh 11 — lebarkan dulu.
    op.alter_column("users", "role", type_=sa.String(16),
                    existing_type=sa.String(6), existing_nullable=False)
    # Role super_admin: instalasi lama tidak punya CHECK role; pasang
    # eksplisit supaya nilai role selalu salah satu dari tiga ini.
    # Fresh install create_all sudah membuat CHECK dari Enum — nama
    # berbeda, jadi cek dulu keberadaan constraint sejenis.
    bind = op.get_bind()
    exists = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass "
            "AND conname='ck_users_role'"
        )
    ).first()
    if not exists:
        op.create_check_constraint(
            "ck_users_role", "users",
            "role IN ('admin', 'viewer', 'super_admin')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    # Turunkan super_admin jadi admin dulu supaya CHECK lama tidak dilanggar
    # dan tidak ada user yang terkunci role tak dikenal kode lama.
    bind.execute(sa.text("UPDATE users SET role='admin' WHERE role='super_admin'"))
    exists = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass "
            "AND conname='ck_users_role'"
        )
    ).first()
    if exists:
        op.drop_constraint("ck_users_role", "users", type_="check")
    op.alter_column("users", "role", type_=sa.String(6),
                    existing_type=sa.String(16), existing_nullable=False)
    op.drop_index("ix_super_admin_audit_tenant_created", table_name="super_admin_audit")
    op.drop_index("ix_super_admin_audit_created_at", table_name="super_admin_audit")
    op.drop_table("super_admin_audit")
