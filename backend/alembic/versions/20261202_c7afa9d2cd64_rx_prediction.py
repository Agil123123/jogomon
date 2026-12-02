"""Add onu_rx_daily + onu_rx_prediction (watchlist "Sinyal Melemah").

onu_rx_daily: rollup harian median Rx per ONU (sumber: onu_optical_history,
diisi inkremental oleh app/services/rx_prediction.py; backfill awal dari
tabel scratch tmp_rx_daily — JANGAN hitung ulang dari 57M baris history).

onu_rx_prediction: satu baris per ONU yang masuk watchlist sinyal melemah
(slope OLS 7 hari + Rx sekarang + proyeksi tembus -27 dBm "jika tren
berlanjut"). BUKAN prediksi LOS — backtest 2 Des 2026 membuktikan tren Rx
TIDAK memprediksi LOS (precision 0-3%, recall 0-0,5%); LOS di jaringan ini
mendadak (listrik mati / kabel putus / ONU dicabut), bukan degradasi
bertahap. Watchlist ini hanya menandai sinyal yang melemah supaya NOC
cek fiber/konektor sebelum ONU masuk ambang warning.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c7afa9d2cd64"
down_revision: Union[str, None] = "fb34cd59bd43"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onu_rx_daily",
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
        sa.Column("rx_med", sa.Float(), nullable=True),
        sa.Column("rx_min", sa.Float(), nullable=True),
        sa.Column("rx_max", sa.Float(), nullable=True),
        sa.Column("n_samples", sa.Integer(), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("onu_id", "day", name="uq_onu_rx_daily_onu_day"),
    )
    op.create_index(
        "ix_onu_rx_daily_onu_day", "onu_rx_daily", ["onu_id", "day"]
    )

    op.create_table(
        "onu_rx_prediction",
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
            unique=True,
        ),
        sa.Column("current_rx", sa.Float(), nullable=True),
        sa.Column("slope_db_per_day", sa.Float(), nullable=True),
        sa.Column("projected_cross_date", sa.Date(), nullable=True),
        sa.Column("days_to_threshold", sa.Float(), nullable=True),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("data_days", sa.Integer(), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_notified_risk", sa.String(16), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_onu_rx_prediction_risk_days",
        "onu_rx_prediction",
        ["risk_level", "days_to_threshold"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_onu_rx_prediction_risk_days", table_name="onu_rx_prediction"
    )
    op.drop_table("onu_rx_prediction")
    op.drop_index("ix_onu_rx_daily_onu_day", table_name="onu_rx_daily")
    op.drop_table("onu_rx_daily")
