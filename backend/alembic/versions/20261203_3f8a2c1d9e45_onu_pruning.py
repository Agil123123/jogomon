"""Add onu_pruning_runs + onu_pruning_audit tables (pruning ONU otomatis).

Job background terpisah (bukan di dalam polling) yang menghapus baris ONU
stale dari DB — ONU yang sudah tidak ada di snapshot live OLT + last_seen
> 1 jam. Prune di dalam polling dicabut Nov 2026 (cascade ke
onu_optical_history 48 jt baris + snapshot degenerat menghapus ONU beneran);
job ini menggantikannya dengan guard (snapshot degenerat, Sraten dikecualikan,
dry-run + backup, batch max 20/OLT).

- onu_pruning_runs: satu baris per siklus (dry-run / apply), ringkasan JSONB.
- onu_pruning_audit: satu baris per ONU yang DIHAPUS (apply saja); FK onu_id
  SET NULL (baris sudah dihapus); backup_table menunjuk tabel backup tanggal.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "3f8a2c1d9e45"
down_revision: Union[str, None] = "2ebd6ed57a10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onu_pruning_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("mode", sa.String(20), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'running'")),
        sa.Column("total_olts_checked", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_candidates", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_deleted", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_skipped", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pruning_runs_started", "onu_pruning_runs", ["started_at"])

    op.create_table(
        "onu_pruning_audit",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onu_pruning_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "olt_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("olts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "onu_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onus.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("pon_label", sa.String(16), nullable=True),
        sa.Column("onu_number", sa.Integer(), nullable=True),
        sa.Column("onu_name", sa.String(120), nullable=True),
        sa.Column("onu_status", sa.String(20), nullable=True),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "deleted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("backup_table", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pruning_audit_run", "onu_pruning_audit", ["run_id"])
    op.create_index("ix_pruning_audit_olt", "onu_pruning_audit", ["olt_id"])


def downgrade() -> None:
    op.drop_index("ix_pruning_audit_olt", table_name="onu_pruning_audit")
    op.drop_index("ix_pruning_audit_run", table_name="onu_pruning_audit")
    op.drop_table("onu_pruning_audit")
    op.drop_index("ix_pruning_runs_started", table_name="onu_pruning_runs")
    op.drop_table("onu_pruning_runs")
