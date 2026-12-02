"""Add onu_provisioning_presets + onu_provisioning_audit tables (Fase 2B #6).

Preset = aturan (conditions) + template konfigurasi ONU (SmartOLT
Authorization Presets, diadaptasi ke HSGQ EPON). MVP = manual apply dengan
preview + persetujuan eksplisit; tidak ada auto-apply / cron.

- onu_provisioning_presets: name unik, olt_id NULL = berlaku semua OLT,
  conditions JSONB {pon, sn_pattern, onu_type, name_pattern},
  template JSONB {naming_pattern, speed_down_kbps, speed_up_kbps,
  vlan, zone}, is_default (satu per OLT — dipaksakan partial unique index
  untuk olt_id non-NULL + logika aplikasi untuk default global).
- onu_provisioning_audit: satu baris per aksi provisioning (apply_preset /
  reboot / set_speed / set_vlan / rename) + dry_run; detail JSONB berisi
  perintah CLI yang dijalankan + nilai sebelum/sesudah; FK ke preset/olt/
  onu ON DELETE SET NULL supaya riwayat bertahan kalau objeknya dihapus.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "2ebd6ed57a10"
down_revision: Union[str, None] = "d8e3f1a2b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onu_provisioning_presets",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "olt_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("olts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "conditions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "template",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "is_default",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(64), nullable=True),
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
        sa.UniqueConstraint("name", name="uq_provisioning_preset_name"),
    )
    # Satu preset default per OLT (olt_id non-NULL). Default global (olt_id
    # NULL) dipaksakan di logika aplikasi (Postgres menganggap NULL berbeda,
    # jadi index ini tidak bisa menangkapnya).
    op.create_index(
        "uq_provisioning_preset_default_per_olt",
        "onu_provisioning_presets",
        ["olt_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND olt_id IS NOT NULL"),
    )
    op.create_index(
        "ix_provisioning_preset_olt_created",
        "onu_provisioning_presets",
        ["olt_id", "created_at"],
    )

    op.create_table(
        "onu_provisioning_audit",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "preset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onu_provisioning_presets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "olt_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("olts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "onu_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("onus.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("pon_label", sa.String(16), nullable=True),
        sa.Column("onu_index", sa.Integer(), nullable=True),
        sa.Column("onu_name", sa.String(120), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("performed_by", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_provisioning_audit_created_at",
        "onu_provisioning_audit",
        ["created_at"],
    )
    op.create_index(
        "ix_provisioning_audit_olt_created",
        "onu_provisioning_audit",
        ["olt_id", "created_at"],
    )
    op.create_index(
        "ix_provisioning_audit_preset_created",
        "onu_provisioning_audit",
        ["preset_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_provisioning_audit_preset_created", table_name="onu_provisioning_audit"
    )
    op.drop_index(
        "ix_provisioning_audit_olt_created", table_name="onu_provisioning_audit"
    )
    op.drop_index(
        "ix_provisioning_audit_created_at", table_name="onu_provisioning_audit"
    )
    op.drop_table("onu_provisioning_audit")
    op.drop_index(
        "ix_provisioning_preset_olt_created",
        table_name="onu_provisioning_presets",
    )
    op.drop_index(
        "uq_provisioning_preset_default_per_olt",
        table_name="onu_provisioning_presets",
    )
    op.drop_table("onu_provisioning_presets")
