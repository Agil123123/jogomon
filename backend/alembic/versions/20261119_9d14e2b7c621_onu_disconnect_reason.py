"""Add ONU disconnect reason and alarm identity details."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9d14e2b7c621"
down_revision: Union[str, None] = "5053f5a394ee"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("onus", sa.Column("disconnect_reason", sa.String(120), nullable=True))
    op.add_column("alarms", sa.Column("onu_name", sa.String(120), nullable=True))
    op.add_column("alarms", sa.Column("onu_index", sa.Integer(), nullable=True))
    op.add_column("alarms", sa.Column("disconnect_reason", sa.String(120), nullable=True))


def downgrade() -> None:
    op.drop_column("alarms", "disconnect_reason")
    op.drop_column("alarms", "onu_index")
    op.drop_column("alarms", "onu_name")
    op.drop_column("onus", "disconnect_reason")
