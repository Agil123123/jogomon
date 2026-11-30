"""Add auto_naming_audit table (audit trail for ONU auto-naming renames).

One row per rename attempt: which OLT / PON / ONU was renamed, old name ->
new name, source (pppoe / lci / static-ip), status (renamed / failed /
save_failed), save result, and whether the row was reconstructed from a
lost cycle report. The poller (app/services/auto_naming.py) inserts rows
best-effort after each OLT save; the audit API (/api/audit/auto-naming)
reads them. Denormalized olt_name / olt_ip survive OLT deletion (the FK
is ON DELETE SET NULL).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "fb34cd59bd43"
down_revision: Union[str, None] = "cc42aff78102"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auto_naming_audit",
        # server_default gen_random_uuid() — wajib sama seperti _uuid_pk()
        # di models (server-side default, bukan Python-side). Tanpa ini,
        # INSERT tanpa id gagal NotNullViolationError.
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "cycle_started_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column(
            "olt_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("olts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("olt_name", sa.String(128), nullable=False),
        sa.Column("olt_ip", sa.String(64), nullable=False),
        sa.Column("pon_label", sa.String(16), nullable=False),
        sa.Column("onu_id", sa.String(16), nullable=False),
        sa.Column("onu_serial", sa.String(64), nullable=True),
        sa.Column("old_name", sa.Text(), nullable=True),
        sa.Column("new_name", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("save_ok", sa.Boolean(), nullable=True),
        sa.Column("save_code", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "reconstructed",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    # Btree indexes serve ORDER BY ... DESC via backward scan, so a plain
    # (created_at) / (olt_id, created_at) index covers the desc ordering
    # the API uses.
    op.create_index(
        "ix_auto_naming_audit_created_at", "auto_naming_audit", ["created_at"]
    )
    op.create_index(
        "ix_auto_naming_audit_olt_created",
        "auto_naming_audit",
        ["olt_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auto_naming_audit_olt_created", table_name="auto_naming_audit")
    op.drop_index("ix_auto_naming_audit_created_at", table_name="auto_naming_audit")
    op.drop_table("auto_naming_audit")
