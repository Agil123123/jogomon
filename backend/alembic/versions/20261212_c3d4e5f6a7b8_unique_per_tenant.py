"""Unique per tenant: nama/IP OLT, username, nama preset (langkah 3).

Dua tenant boleh punya OLT bernama sama / IP private sama / username
sama / preset sama. Email user tetap unik global (login SaaS).
Nama constraint lama dicari dinamis (default Postgres *_key untuk
unique kolom tunggal dari create_all/migrasi lama).
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_c3d4e5f6a7b8"
down_revision = "20261212_b2c3d4e5f6a7"
branch_labels = None
depends_on = None

# (tabel, kolom lama unik tunggal, constraint baru, kolom baru)
CHANGES = [
    ("olts", "name", "uq_olts_tenant_name", ["tenant_id", "name"]),
    ("olts", "ip_address", "uq_olts_tenant_ip", ["tenant_id", "ip_address"]),
    ("users", "username", "uq_users_tenant_username", ["tenant_id", "username"]),
    (
        "onu_provisioning_presets",
        "name",
        "uq_provisioning_preset_tenant_name",
        ["tenant_id", "name"],
    ),
]


def _drop_single_unique(conn, table: str, column: str) -> None:
    rows = conn.execute(
        sa.text(
            """
            SELECT con.conname
            FROM pg_constraint con
            JOIN pg_class rel ON rel.oid = con.conrelid
            JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
            WHERE nsp.nspname = 'public' AND rel.relname = :table
              AND con.contype = 'u'
              AND (SELECT array_agg(att.attname::text ORDER BY att.attname::text)
                   FROM unnest(con.conkey) AS k
                   JOIN pg_attribute att
                     ON att.attrelid = rel.oid AND att.attnum = k)
                  = ARRAY[:column]
            """
        ),
        {"table": table, "column": column},
    ).all()
    for (name,) in rows:
        op.drop_constraint(name, table, type_="unique")


def upgrade() -> None:
    conn = op.get_bind()
    for table, column, new_name, columns in CHANGES:
        _drop_single_unique(conn, table, column)
        op.create_unique_constraint(new_name, table, columns)


def downgrade() -> None:
    # Bisa gagal bila sudah ada nama/IP/username sama antar tenant —
    # itu memang tidak bisa diwakili skema lama.
    for table, column, new_name, _columns in reversed(CHANGES):
        op.drop_constraint(new_name, table, type_="unique")
        op.create_unique_constraint(f"{table}_{column}_key", table, [column])
