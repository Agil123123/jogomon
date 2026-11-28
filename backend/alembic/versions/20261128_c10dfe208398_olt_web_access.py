"""Add Web API access columns to OLTs (C-Data FD1604S without usable SSH)."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c10dfe208398"
down_revision: Union[str, None] = "df48cf14fb93"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "olts",
        sa.Column("web_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "olts",
        sa.Column("web_port", sa.Integer(), server_default="80", nullable=False),
    )
    op.add_column("olts", sa.Column("web_username", sa.String(64), nullable=True))
    op.add_column("olts", sa.Column("web_password", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_olt_web_port", "olts", "web_port > 0 AND web_port <= 65535"
    )


def downgrade() -> None:
    op.drop_constraint("ck_olt_web_port", "olts", type_="check")
    op.drop_column("olts", "web_password")
    op.drop_column("olts", "web_username")
    op.drop_column("olts", "web_port")
    op.drop_column("olts", "web_enabled")
