"""Add onus.last_seen_live (pruning sekali jalan — poller menandai, deleter membaca).

Sekali jalan (4 Des 2026): poller sudah login + fetch snapshot live tiap
~2-3 menit. Fetch live kedua oleh job pruning (tiap 6 jam, ~4,5 menit)
redundan. Mulai revisi ini, poller menulis `last_seen_live` (= terakhir
ONU muncul di snapshot live, status APA PUN — online, offline, maupun
UNKNOWN) untuk SETIAP ONU yang ada di snapshot, lewat kolom tambahan di
upsert yang sudah ada. Deleter pruning tidak lagi fetch live; ia mencari
kandidat dari DB: last_seen_live lebih tua dari ambang (1 jam).

Semantik (jangan tertukar):
- `last_seen` = terakhir terlihat ONLINE. Jangan diubah.
- `last_seen_live` = terakhir MUNCUL di snapshot live (online maupun
  offline). ONU offline-tapi-terdaftar ADA di snapshot (sebagai offline)
  -> last_seen_live-nya fresh -> BUKAN kandidat. Hanya ONU yang ABSEN
  dari snapshot yang last_seen_live-nya menua.

KRITIS — backfill: baris yang sudah ada diisi `now()`, BUKAN dari
`last_seen`. Alasan: `last_seen` = terakhir ONLINE — ONU offline-tapi-
masih-terdaftar punya `last_seen` berhari-hari lalu padahal masih ada di
OLT; bila di-backfill dari `last_seen`, mereka langsung jadi kandidat dan
terhapus secara salah. Backfill `now()` berarti deleter baru mulai
mengidentifikasi kandidat ~1 jam setelah deploy — itu benar dan aman.

Indeks (pon_id, last_seen_live) untuk query kandidat deleter per OLT.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261204_1f824f7665b8"
down_revision: Union[str, None] = "3f8a2c1d9e45"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "onus",
        sa.Column("last_seen_live", sa.DateTime(timezone=True), nullable=True),
    )
    # Backfill AMAN: now() untuk semua baris yang ada (bukan last_seen —
    # lihat docstring di atas; backfill dari last_seen akan salah
    # menandai ONU offline-tapi-terdaftar sebagai kandidat).
    op.execute("UPDATE onus SET last_seen_live = now()")
    op.create_index(
        "ix_onus_pon_last_seen_live", "onus", ["pon_id", "last_seen_live"]
    )


def downgrade() -> None:
    op.drop_index("ix_onus_pon_last_seen_live", table_name="onus")
    op.drop_column("onus", "last_seen_live")
