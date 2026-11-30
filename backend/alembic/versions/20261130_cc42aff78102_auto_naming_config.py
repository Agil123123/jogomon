"""Add auto_naming_config singleton table (ONU auto-naming poller settings).

The poller itself (app/services/auto_naming.py) reads its live/stop switch
from this table via the scheduler loop, which translates the row into env
vars for the subprocess that runs the cycle. The toggle in Settings flips
`enabled` here — no backend restart is needed for it to take effect.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "cc42aff78102"
down_revision: Union[str, None] = "c10dfe208398"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auto_naming_config",
        # server_default gen_random_uuid() — wajib sama seperti _uuid_pk()
        # di models (server-side default, bukan Python-side). Tanpa ini,
        # INSERT tanpa id gagal NotNullViolationError.
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), server_default="60", nullable=False),
        sa.Column("max_per_olt", sa.Integer(), server_default="5", nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_check_constraint(
        "ck_auto_naming_limits",
        "auto_naming_config",
        "interval_minutes >= 15 AND interval_minutes <= 1440 "
        "AND max_per_olt >= 1 AND max_per_olt <= 20",
    )


def downgrade() -> None:
    op.drop_constraint("ck_auto_naming_limits", "auto_naming_config", type_="check")
    op.drop_table("auto_naming_config")
