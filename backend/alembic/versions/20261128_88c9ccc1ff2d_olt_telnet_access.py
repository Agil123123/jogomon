"""Add Telnet access columns to OLTs (JL04-L3 mini without SSH)."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "88c9ccc1ff2d"
down_revision: Union[str, None] = "9d14e2b7c621"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "olts",
        sa.Column("telnet_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "olts",
        sa.Column("telnet_port", sa.Integer(), server_default="23", nullable=False),
    )
    op.create_check_constraint(
        "ck_olt_telnet_port", "olts", "telnet_port > 0 AND telnet_port <= 65535"
    )


def downgrade() -> None:
    op.drop_constraint("ck_olt_telnet_port", "olts", type_="check")
    op.drop_column("olts", "telnet_port")
    op.drop_column("olts", "telnet_enabled")
