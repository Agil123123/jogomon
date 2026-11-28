"""Widen polling_logs.protocol to fit 'telnet' (was VARCHAR(4))."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "df48cf14fb93"
down_revision: Union[str, None] = "88c9ccc1ff2d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # _enum() membuat VARCHAR sepanjang nilai enum terpanjang saat itu
    # ('snmp' = 4). 'telnet' (6) tidak muat -> widen ke 10.
    op.alter_column(
        "polling_logs",
        "protocol",
        type_=sa.String(10),
        existing_type=sa.String(4),
    )


def downgrade() -> None:
    op.alter_column(
        "polling_logs",
        "protocol",
        type_=sa.String(4),
        existing_type=sa.String(10),
    )
