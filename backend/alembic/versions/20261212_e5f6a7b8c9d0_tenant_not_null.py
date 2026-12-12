"""SaaS Tahap B langkah 5: tenant_id NOT NULL di 24 tabel tenant.

Desain: workspace/jogomon/saas-arsitektur.md §7 langkah 5.

Pra-cek 12 Des 2026: NULL tenant_id = 0 di semua 24 tabel, test dan
produksi (termasuk onu_optical_history ±72 jt baris). Semua jalur tulis
sudah tenant-scoped sejak langkah 3-4 dan server default tenant bawaan
tetap ada sebagai pengaman insert SQL mentah self-hosted.

Cara aman tabel besar: per tabel tambah CHECK (tenant_id IS NOT NULL)
NOT VALID -> VALIDATE (scan SHARE UPDATE EXCLUSIVE, tidak memblokir
tulis) -> SET NOT NULL (lock ACCESS EXCLUSIVE sesaat, tanpa scan ulang
karena check tervalidasi membuktikan tidak ada NULL) -> drop check
redundan. Semua di autocommit_block per tabel supaya lock tidak ditahan
sepanjang migrasi.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261212_e5f6a7b8c9d0"
down_revision: Union[str, None] = "20261212_d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_TABLES = [
    "olts",
    "pons",
    "onus",
    "onu_optical_history",
    "onu_rx_daily",
    "onu_rx_prediction",
    "uplink_ports",
    "traffic_history",
    "onu_traffic_daily",
    "alarms",
    "polling_logs",
    "auto_naming_audit",
    "onu_provisioning_presets",
    "onu_provisioning_audit",
    "thresholds",
    "polling_intervals",
    "telegram_config",
    "auto_naming_config",
    "users",
    "onu_pruning_runs",
    "onu_pruning_audit",
    "onu_name_recon_runs",
    "onu_name_recon_audit",
    "auto_apply_config",
]


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for table in TENANT_TABLES:
            check = f"ck_{table}_tenant_not_null"
            op.execute(
                f'ALTER TABLE "{table}" ADD CONSTRAINT {check} '
                "CHECK (tenant_id IS NOT NULL) NOT VALID"
            )
            op.execute(f'ALTER TABLE "{table}" VALIDATE CONSTRAINT {check}')
            op.execute(f'ALTER TABLE "{table}" ALTER COLUMN tenant_id SET NOT NULL')
            op.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT {check}')


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table in TENANT_TABLES:
            op.execute(
                f'ALTER TABLE "{table}" ALTER COLUMN tenant_id DROP NOT NULL'
            )
