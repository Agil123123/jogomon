"""initial_schema

Revision ID: 5053f5a394ee
Revises:
Create Date: 2026-09-11 09:48:16.581585

Baseline migration — KOSONG, tidak membuat tabel apa pun. Hanya anchor
point untuk rantai migrasi.

Skema DB baru TIDAK dibuat oleh migrasi ini, melainkan oleh init_db()
(create_all dari model) di entrypoint, lalu `alembic stamp head`
menandai DB sebagai head. JANGAN jalankan `alembic upgrade head` di DB
kosong — migrasi add_column sesudah baseline akan gagal karena tabelnya
belum ada (relation "onus" does not exist).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5053f5a394ee'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Baseline kosong — sengaja. Skema dibuat oleh init_db() (create_all)
    # di entrypoint sebelum stamp head. Lihat backend/entrypoint.sh.
    pass


def downgrade() -> None:
    # Downgrade tidak disediakan untuk baseline.
    # Kalau perlu rollback total, drop DB dan rebuild dari model.
    pass
