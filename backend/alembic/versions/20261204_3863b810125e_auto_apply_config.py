"""Add auto_apply_config table (toggle auto-apply loop terjadwal, DB-backed).

Sumber kebenaran TUNGGAL sesudah seeding pertama — mengikuti pola
auto-naming (singleton row, seed dari env var saat pertama dibaca, toggle
di Settings memperbarui baris tanpa restart, loop membaca DB tiap siklus).

- auto_apply_config: satu baris. name_recon_auto_apply (loop rekonsiliasi
  nama 6 jam boleh UPDATE nama di DB), pruning_auto_apply (loop pruning
  1 jam boleh DELETE baris ONU stale). Keduanya default False (dry-run
  saja) bila env var tidak disetel saat seeding.

Env var HANYA seed awal (sekali, saat baris belum ada):
- ONU_NAME_RECON_AUTO_APPLY -> name_recon_auto_apply
- ONU_PRUNE_AUTO_APPLY -> pruning_auto_apply
Menghapus env var sesudah seeding TIDAK mengubah nilai DB. Di server
produksi saat migrasi ini dibuat, keduanya sudah `true` di drop-in
systemd — seeding pertama akan membaca nilai itu (true), jadi state ON
tidak hilang.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "3863b810125e"
down_revision: Union[str, None] = "4d5e6f7a8b9c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auto_apply_config",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "name_recon_auto_apply",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "pruning_auto_apply",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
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


def downgrade() -> None:
    op.drop_table("auto_apply_config")
