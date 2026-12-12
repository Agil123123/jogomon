"""SaaS Tahap B langkah 4: RLS ketat + bypass internal eksplisit.

Desain: workspace/jogomon/saas-arsitektur.md §2.4 + §7 langkah 4.

Policy lama (langkah 2) longgar: context kosong = semua baris terlihat.
Sesudah job background per tenant (langkah 4) policy diketatkan:

  baris terlihat/tertulis bila
    app.bypass_rls = 'on'                      (jalur internal tepercaya)
    ATAU tenant_id = app.tenant_id             (context tenant)

Tanpa context dan tanpa bypass = tidak lihat apa-apa (fail-closed).
Bypass hanya dipasang kode internal (lookup login, seed, daftar tenant
scheduler) lewat contextvar proses — client tidak punya cara
memasangnya. Tabel tenants/plans tetap tidak di-RLS.

Juga: grant CREATE di schema public ke pantau_app (best-effort) supaya
job pruning/recon yang kini jalan dengan SET LOCAL ROLE pantau_app
tetap bisa membuat tabel backup CTAS di instalasi Docker.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261212_d4e5f6a7b8c9"
down_revision: Union[str, None] = "20261212_c3d4e5f6a7b8"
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

POLICY_NAME = "tenant_isolation"

# NULLIF penting: ''::uuid error walau cabang bypass true (cast dievaluasi
# planner), terbukti di test 12 Des 2026. NULLIF('','')::uuid = NULL,
# perbandingan tenant_id = NULL -> false, fail-closed tanpa error.
STRICT_EXPR = (
    "(current_setting('app.bypass_rls', true) = 'on'"
    " OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
)

LOOSE_EXPR = (
    "(NULLIF(current_setting('app.tenant_id', true), '') IS NULL"
    " OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
)


def _replace_policy(expr: str) -> None:
    for table in TENANT_TABLES:
        op.execute(f'DROP POLICY IF EXISTS {POLICY_NAME} ON "{table}"')
        op.execute(
            f'CREATE POLICY {POLICY_NAME} ON "{table}" '
            f"USING {expr} WITH CHECK {expr}"
        )


def upgrade() -> None:
    _replace_policy(STRICT_EXPR)
    # Best-effort: role pantau_app (instalasi Docker) butuh CREATE untuk
    # tabel backup pruning/recon + DML tabel baru sejak grant terakhir.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'pantau_app') THEN
                EXECUTE 'GRANT CREATE ON SCHEMA public TO pantau_app';
                EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE '
                    'ON ALL TABLES IN SCHEMA public TO pantau_app';
                EXECUTE 'GRANT USAGE, SELECT, UPDATE '
                    'ON ALL SEQUENCES IN SCHEMA public TO pantau_app';
            END IF;
        EXCEPTION WHEN insufficient_privilege THEN
            RAISE NOTICE 'grant pantau_app dilewati: privilege kurang';
        END
        $$
        """
    )


def downgrade() -> None:
    _replace_policy(LOOSE_EXPR)
