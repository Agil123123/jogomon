"""SaaS Tahap B langkah 2: RLS policy longgar di 24 tabel tenant.

Desain: workspace/jogomon/saas-arsitektur.md §2.4 + §7 langkah 2
(12 Des 2026).

Policy tahap ini SENGAJA longgar:
  baris terlihat/tertulis bila app.tenant_id belum diset/kosong
  ATAU tenant_id baris cocok dengan app.tenant_id.

Alasan: job background (poller, pruning, recon, auto-naming) belum
tenant-aware (langkah 4) dan login butuh lookup user sebelum tenant
diketahui. Request terautentikasi memasang app.tenant_id dari user
(contextvar + SET LOCAL di app/database.py), jadi jalur API langsung
terisolasi RLS walau query belum di-scope per tenant (langkah 3).
Pengetatan (tanpa cabang kosong) menyusul setelah langkah 3-4.

FORCE ROW LEVEL SECURITY: owner tabel pun kena policy. Tapi superuser
tetap bypass RLS, dan instalasi Docker memakai user superuser bawaan
image Postgres — jadi migrasi ini juga membuat role NOLOGIN
`pantau_app` (bukan superuser, bukan BYPASSRLS) + grant DML semua
tabel/sequence. Sesi request terautentikasi menjalankan
SET LOCAL ROLE pantau_app (app/database.py) sehingga policy benar-benar
menegakkan isolasi di instalasi mana pun, tanpa mengubah DATABASE_URL
atau memisahkan user migrasi dari user aplikasi di tahap ini.
Tabel tenants/plans TIDAK di-RLS (dibaca saat login/seed).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261212_b2c3d4e5f6a7"
down_revision: Union[str, None] = "20261212_a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Selaras TENANT_TABLES migrasi langkah 1 (24 tabel aplikasi).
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

# Cabang kosong = jalur tanpa context (publik/background) tetap jalan.
# tenant_id NULL tidak cocok dengan context apa pun (fail-closed).
POLICY_EXPR = (
    "(current_setting('app.tenant_id', true) IS NULL"
    " OR current_setting('app.tenant_id', true) = ''"
    " OR tenant_id = current_setting('app.tenant_id', true)::uuid)"
)


APP_ROLE = "pantau_app"


def upgrade() -> None:
    # Role aplikasi non-superuser untuk sesi terautentikasi, BEST-EFFORT:
    # instalasi Docker (user superuser) berhasil membuatnya; instalasi
    # dengan user aplikasi non-superuser tanpa CREATEROLE (mis. produksi
    # Joglonet) melewatinya — di sana RLS tetap menegakkan lewat FORCE
    # karena user aplikasinya memang bukan superuser/BYPASSRLS, dan
    # SET LOCAL ROLE di aplikasi sudah diguard keberadaan role.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE '
                'ON ALL TABLES IN SCHEMA public TO {APP_ROLE}';
            EXECUTE 'GRANT USAGE, SELECT, UPDATE '
                'ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}';
            EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}';
            EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                'GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {APP_ROLE}';
        EXCEPTION WHEN insufficient_privilege THEN
            RAISE NOTICE 'pantau_app dilewati: user migrasi tanpa CREATEROLE';
        END
        $$
        """
    )
    for table in TENANT_TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        op.execute(
            f'CREATE POLICY {POLICY_NAME} ON "{table}" '
            f"USING {POLICY_EXPR} WITH CHECK {POLICY_EXPR}"
        )


def downgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f'DROP POLICY IF EXISTS {POLICY_NAME} ON "{table}"')
        op.execute(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
    # Guard EXISTS: downgrade harus tetap jalan walau role belum pernah
    # dibuat (mis. DB yang naik pakai versi awal migrasi ini).
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                    'REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}';
                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                    'REVOKE USAGE, SELECT, UPDATE ON SEQUENCES FROM {APP_ROLE}';
                EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}';
                EXECUTE 'DROP ROLE {APP_ROLE}';
            END IF;
        EXCEPTION WHEN insufficient_privilege THEN
            RAISE NOTICE 'pantau_app tidak di-drop: privilege kurang';
        END
        $$
        """
    )
