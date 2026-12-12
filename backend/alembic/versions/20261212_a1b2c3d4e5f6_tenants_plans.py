"""SaaS Tahap B langkah 1: plans + tenants + tenant_id di semua tabel aplikasi.

Desain: workspace/jogomon/saas-arsitektur.md §2 + §7 langkah 1 (12 Des 2026).
Hanya skema + seed — belum scoping query, belum RLS, login belum email.

Keamanan tabel besar (onu_optical_history 72 jt baris di produksi):
- tenant_id ditambah DENGAN DEFAULT tenant bawaan (Postgres fast-default,
  metadata-only, tanpa rewrite/backfill massal).
- Semua operasi tabel lama jalan di autocommit_block: lock ACCESS EXCLUSIVE
  add-column hanya milidetik per tabel, tidak ditahan sepanjang migrasi.
- FK ditambah NOT VALID lalu VALIDATE (SHARE UPDATE EXCLUSIVE, tidak
  memblokir tulis; scan validasi optical bisa puluhan detik tapi polling
  tetap jalan).
- Index tenant_id tabel kecil-menengah dibuat CONCURRENTLY di sini.
  Index 4 tabel besar (onu_optical_history komposit, polling_logs,
  traffic_history, alarms) dibuat terpisah oleh
  backend/scripts/create_tenant_indexes.py (idempoten, CONCURRENTLY).
"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261212_a1b2c3d4e5f6"
down_revision: Union[str, None] = "3863b810125e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_TENANT_ID = "00000000-0000-4000-8000-000000000001"
PLAN_STARTER_ID = "00000000-0000-4000-8000-000000000011"
PLAN_GROWTH_ID = "00000000-0000-4000-8000-000000000012"
PLAN_SCALE_ID = "00000000-0000-4000-8000-000000000013"

# Semua tabel aplikasi milik tenant (24 tabel model saat migrasi ini dibuat).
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

# Index di migrasi ini (kecil-menengah). Tabel besar: script terpisah.
INDEX_TABLES = [
    t
    for t in TENANT_TABLES
    if t
    not in ("onu_optical_history", "polling_logs", "traffic_history", "alarms")
]


def _timestamps():
    return [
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
    ]


def upgrade() -> None:
    # --- plans + tenants + seed (transaksi biasa, tabel baru) ---
    op.create_table(
        "plans",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("max_olt", sa.Integer()),
        sa.Column("max_onu", sa.Integer()),
        sa.Column("price_monthly_idr", sa.Integer(), nullable=False),
        sa.Column("optical_retention_days", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "tenants",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "trial",
                "active",
                "past_due",
                "read_only",
                "suspended",
                "cancelled",
                name="tenant_status",
                native_enum=False,
            ),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True)),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
        sa.ForeignKeyConstraint(["plan_id"], ["plans.id"]),
    )

    bind = op.get_bind()
    brand = os.environ.get("BRAND_COMPANY_NAME") or "Default"
    bind.execute(
        sa.text(
            "INSERT INTO plans (id, name, max_olt, max_onu,"
            " price_monthly_idr, optical_retention_days) VALUES"
            " (:starter, 'Starter', 5, 500, 249000, 30),"
            " (:growth, 'Growth', 20, 3000, 999000, 90),"
            " (:scale, 'Scale', NULL, NULL, 1990000, 90)"
            " ON CONFLICT (id) DO NOTHING"
        ),
        {
            "starter": PLAN_STARTER_ID,
            "growth": PLAN_GROWTH_ID,
            "scale": PLAN_SCALE_ID,
        },
    )
    bind.execute(
        sa.text(
            "INSERT INTO tenants (id, slug, name, status, plan_id) VALUES"
            " (:id, 'default', :name, 'active', :plan)"
            " ON CONFLICT (id) DO NOTHING"
        ),
        {"id": DEFAULT_TENANT_ID, "name": brand, "plan": PLAN_SCALE_ID},
    )

    # --- tenant_id + email + FK + index kecil (autocommit per statement) ---
    with op.get_context().autocommit_block():
        for table in TENANT_TABLES:
            op.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS tenant_id uuid"
                f" DEFAULT '{DEFAULT_TENANT_ID}'::uuid"
            )
        op.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS email varchar(255)"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)"
        )
        for table in TENANT_TABLES:
            fk = f"fk_{table}_tenant_id_tenants"
            op.execute(
                f"DO $$ BEGIN"
                f" IF NOT EXISTS (SELECT 1 FROM pg_constraint"
                f" WHERE conname = '{fk}') THEN"
                f" ALTER TABLE {table} ADD CONSTRAINT {fk}"
                f" FOREIGN KEY (tenant_id) REFERENCES tenants(id) NOT VALID;"
                f" END IF; END $$"
            )
            op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {fk}")
        for table in INDEX_TABLES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS"
                f" ix_{table}_tenant_id ON {table} (tenant_id)"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table in INDEX_TABLES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS ix_{table}_tenant_id")
        # Index tabel besar (script terpisah) ikut dibuang supaya kolom bisa drop.
        op.execute(
            "DROP INDEX CONCURRENTLY IF EXISTS"
            " ix_onu_optical_history_tenant_onu_ts"
        )
        for table in ("polling_logs", "traffic_history", "alarms"):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS ix_{table}_tenant_id")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_users_email")
        for table in TENANT_TABLES:
            op.execute(
                f"ALTER TABLE {table}"
                f" DROP CONSTRAINT IF EXISTS fk_{table}_tenant_id_tenants"
            )
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS tenant_id")
        op.execute("ALTER TABLE users DROP COLUMN IF EXISTS email")
    op.drop_table("tenants")
    op.drop_table("plans")
