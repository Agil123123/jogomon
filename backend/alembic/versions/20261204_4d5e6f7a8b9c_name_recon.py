"""Add onu_name_recon_runs + onu_name_recon_audit tables (rekonsiliasi nama ONU dari web perangkat).

Nama ONU di DB terpotong ~12 karakter karena poller membaca CLI HSGQ yang
kolom namanya 12 karakter lebar. Nama lengkap (sampai 26 karakter) tersimpan
penuh di config perangkat dan dibaca per-ONU dari web
`/onumgmt?form=base-info` — bulk `/onutable` MENGEMBALIKAN BODY KOSONG di
semua HSGQ kecuali Ngawen (yang dikecualikan karena web-nya beku sejak
14 Nov 2026). Service hanya menulis ke DB (tidak ada rename/save/reboot/
deregister ke perangkat); Sraten + Ngawen dikecualikan selamanya.

- onu_name_recon_runs: satu baris per siklus (dry-run / apply), ringkasan JSONB.
- onu_name_recon_audit: satu baris per ONU yang NAMANYA DI-UPDATE (apply
  saja); old_name/new_name didenormalisasi; backup_table menunjuk tabel
  backup tanggal.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "4d5e6f7a8b9c"
down_revision: Union[str, None] = "20261204_1f824f7665b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onu_name_recon_runs",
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
        sa.Column("total_updated", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_skipped", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_name_recon_runs_started", "onu_name_recon_runs", ["started_at"])

    op.create_table(
        "onu_name_recon_audit",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onu_name_recon_runs.id", ondelete="CASCADE"),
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
        sa.Column("old_name", sa.String(120), nullable=True),
        sa.Column("new_name", sa.String(120), nullable=True),
        sa.Column("onu_status", sa.String(20), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("backup_table", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_name_recon_audit_run", "onu_name_recon_audit", ["run_id"])
    op.create_index("ix_name_recon_audit_olt", "onu_name_recon_audit", ["olt_id"])


def downgrade() -> None:
    op.drop_index("ix_name_recon_audit_olt", table_name="onu_name_recon_audit")
    op.drop_index("ix_name_recon_audit_run", table_name="onu_name_recon_audit")
    op.drop_table("onu_name_recon_audit")
    op.drop_index("ix_name_recon_runs_started", table_name="onu_name_recon_runs")
    op.drop_table("onu_name_recon_runs")
