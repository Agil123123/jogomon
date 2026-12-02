"""Add onu_traffic_daily (akumulasi GB per pelanggan).

Satu baris per (onu_id, day) — BUKAN histori per-poll (itu akan jadi
~2 juta baris/hari di 3.400 ONU, tidak layak; histori optik saja sudah
57 juta baris / 11 GB). Diisi inkremental oleh scheduler di tiap siklus
poll (bulk upsert per OLT): bytes += rate x selang_sejak_sampel_terakhir,
hanya kalau selang 1..600 detik. Sampel pertama suatu hari menyumbang
0 byte. GB yang dihasilkan adalah ESTIMASI dari sampel ~140 detik
(bukan angka billing-grade) — UI menampilkan cakupan datanya.

Data per-ONU mulai terkumpul 2 Des 2026 (HSGQ via SNMP ifTable);
VSOL/HIOSO/C-Data belum menyediakan counter per-ONU (lihat DESIGN.md).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d8e3f1a2b4c5"
down_revision: Union[str, None] = "c7afa9d2cd64"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onu_traffic_daily",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "onu_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onus.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("bytes_in", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("bytes_out", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("samples", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_sample_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sample_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rate_in_mbps", sa.Float(), nullable=True),
        sa.Column("rate_out_mbps", sa.Float(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("onu_id", "day", name="uq_onu_traffic_daily_onu_day"),
    )
    op.create_index(
        "ix_onu_traffic_daily_onu_day", "onu_traffic_daily", ["onu_id", "day"]
    )
    op.create_index("ix_onu_traffic_daily_day", "onu_traffic_daily", ["day"])


def downgrade() -> None:
    op.drop_index("ix_onu_traffic_daily_day", table_name="onu_traffic_daily")
    op.drop_index("ix_onu_traffic_daily_onu_day", table_name="onu_traffic_daily")
    op.drop_table("onu_traffic_daily")
