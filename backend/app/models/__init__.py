"""Model SQLAlchemy 2.0 — hierarki OLT → PON → ONU plus tabel pendukung.

Konvensi:
- PK UUID (server-side `gen_random_uuid()`, butuh ekstensi pgcrypto/pg13+).
- Semua timestamp timezone-aware.
- Enum disimpan sebagai VARCHAR + CHECK (`native_enum=False`) supaya nambah
  nilai baru tidak perlu ALTER TYPE.
- Unique constraint dipakai sebagai kunci idempotent upsert oleh collector.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, get_tenant_context

# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------


class DeviceStatus(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


class PortStatus(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    STANDBY = "standby"


class AlarmSeverity(str, enum.Enum):
    CRITICAL = "critical"  # SEV-1
    WARNING = "warning"  # SEV-2
    INFO = "info"  # SEV-3


class AlarmStatus(str, enum.Enum):
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    CLOSED = "closed"


class AlarmType(str, enum.Enum):
    LOS = "los"
    HIGH_ATTENUATION = "high_attenuation"
    OLT_UNREACHABLE = "olt_unreachable"
    LASER_OUT = "laser_out"


class PollingProtocol(str, enum.Enum):
    SSH = "ssh"
    SNMP = "snmp"
    TELNET = "telnet"
    WEB = "web"


class PollingStatus(str, enum.Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    VIEWER = "viewer"
    # Operator platform SaaS (langkah 6). Hanya dibuat/dipromosikan lewat
    # script server, tidak pernah lewat API publik/signup.
    SUPER_ADMIN = "super_admin"


class TenantStatus(str, enum.Enum):
    TRIAL = "trial"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    READ_ONLY = "read_only"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


def _enum(py_enum: type[enum.Enum], name: str) -> Enum:
    """VARCHAR + CHECK, nilai kolom = value enum (bukan nama atribut)."""
    return Enum(
        py_enum,
        name=name,
        native_enum=False,
        validate_strings=True,
        values_callable=lambda e: [member.value for member in e],
    )


def _uuid_pk():
    """Factory PK UUID — objek `mapped_column` tidak boleh dipakai ulang antar tabel."""
    return mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

# Grup default untuk OLT yang belum dikelompokkan. Disimpan eksplisit (bukan NULL)
# supaya GROUP BY dan filter tidak perlu COALESCE di setiap query.
UNGROUPED = "Ungrouped"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# Tenant bawaan instalasi self-hosted (SaaS Tahap B langkah 1, 12 Des 2026).
# UUID tetap supaya migrasi, seed, dan default kolom selalu menunjuk baris
# yang sama di semua instalasi. Self-hosted = satu tenant ini; SaaS menambah
# tenant lain di tabel yang sama. Scoping query/RLS menyusul langkah 2-3 —
# untuk sekarang tenant_id hanya kolom + default, perilaku aplikasi sama.
DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def _default_tenant_id() -> uuid.UUID:
    """Tenant untuk baris baru: context request bila ada, else bawaan.

    Langkah 2: insert ORM di request terautentikasi otomatis milik
    tenant user-nya (tanpa ini, baris config singleton tenant baru
    tertolak WITH CHECK RLS karena default-nya tenant bawaan).
    Job background tanpa context tetap tenant bawaan.
    """
    return get_tenant_context() or DEFAULT_TENANT_ID


class TenantMixin:
    """Kolom tenant_id untuk semua tabel milik tenant (24 tabel aplikasi).

    NOT NULL sejak langkah 5 (semua jalur tulis tenant-scoped langkah
    3-4). Default Python sadar-context (langkah 2); server_default tetap
    tenant bawaan sebagai pengaman insert SQL mentah self-hosted — RLS
    WITH CHECK tetap menolak insert tenant salah saat context tenant lain.
    """

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id"),
        nullable=False,
        default=_default_tenant_id,
        server_default=text("'00000000-0000-4000-8000-000000000001'::uuid"),
    )


class Plan(TimestampMixin, Base):
    """Paket langganan SaaS. max_olt/max_onu NULL = tanpa batas (Scale)."""

    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    max_olt: Mapped[int | None] = mapped_column(Integer)
    max_onu: Mapped[int | None] = mapped_column(Integer)
    price_monthly_idr: Mapped[int] = mapped_column(Integer, nullable=False)
    optical_retention_days: Mapped[int] = mapped_column(Integer, nullable=False)

    def __repr__(self) -> str:
        return f"<Plan {self.name}>"


class Tenant(TimestampMixin, Base):
    """Satu ISP pelanggan SaaS; instalasi self-hosted punya satu tenant bawaan."""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[TenantStatus] = mapped_column(
        _enum(TenantStatus, "tenant_status"),
        default=TenantStatus.ACTIVE,
        server_default=text("'active'"),
        nullable=False,
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("plans.id")
    )
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<Tenant {self.slug} ({self.status})>"


# --------------------------------------------------------------------------
# Core hierarchy
# --------------------------------------------------------------------------


class OLT(TimestampMixin, TenantMixin, Base):
    __tablename__ = "olts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    vendor: Mapped[str] = mapped_column(String(50), nullable=False, default="HSGQ-E04MID")
    # Site cluster untuk scoping dashboard NOC, mis. "Klaten" / "Kebumen".
    group: Mapped[str] = mapped_column(
        String(80), nullable=False, default=UNGROUPED, server_default=UNGROUPED, index=True
    )
    ip_address: Mapped[str] = mapped_column(String(45), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    # --- Akses SSH ---
    ssh_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ssh_username: Mapped[str | None] = mapped_column(String(64))
    # Ciphertext Fernet kalau CREDENTIAL_KEY diset; plain-text kalau tidak (dev only).
    ssh_password: Mapped[str | None] = mapped_column(Text)
    ssh_port: Mapped[int] = mapped_column(Integer, default=22, nullable=False)

    # --- Akses Telnet (JL04-L3 mini tanpa SSH, mis. V1600D-MINI) ---
    # Memakai kredensial yang sama dengan SSH (ssh_username/ssh_password).
    telnet_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    telnet_port: Mapped[int] = mapped_column(Integer, default=23, nullable=False)

    # --- Akses Web API (C-Data FD1604S, SSH tanpa shell) ---
    # Kredensial web SENDIRI (web_username/web_password) — pada .38 factory
    # default admin/admin, BERBEDA dari password SSH fleet.
    web_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    web_port: Mapped[int] = mapped_column(Integer, default=80, nullable=False)
    web_username: Mapped[str | None] = mapped_column(String(64))
    # Ciphertext Fernet kalau CREDENTIAL_KEY diset; plain-text kalau tidak (dev only).
    web_password: Mapped[str | None] = mapped_column(Text)

    # --- Akses SNMP ---
    snmp_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    snmp_version: Mapped[str] = mapped_column(String(10), default="v2c", nullable=False)
    snmp_community: Mapped[str | None] = mapped_column(Text)
    snmp_port: Mapped[int] = mapped_column(Integer, default=161, nullable=False)

    # --- Telemetry chassis (hasil polling terakhir) ---
    status: Mapped[DeviceStatus] = mapped_column(
        _enum(DeviceStatus, "device_status"), default=DeviceStatus.UNKNOWN, nullable=False
    )
    cpu_usage: Mapped[float | None] = mapped_column(Float)
    memory_usage: Mapped[float | None] = mapped_column(Float)
    temperature: Mapped[float | None] = mapped_column(Float)
    uptime: Mapped[int | None] = mapped_column(Integer)  # detik
    firmware: Mapped[str | None] = mapped_column(String(80))
    traffic_in_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    traffic_out_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    pons: Mapped[list[PON]] = relationship(
        back_populates="olt", cascade="all, delete-orphan", passive_deletes=True
    )
    uplinks: Mapped[list[UplinkPort]] = relationship(
        back_populates="olt", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint("ssh_port > 0 AND ssh_port <= 65535", name="ck_olt_ssh_port"),
        CheckConstraint("snmp_port > 0 AND snmp_port <= 65535", name="ck_olt_snmp_port"),
        CheckConstraint(
            "telnet_port > 0 AND telnet_port <= 65535", name="ck_olt_telnet_port"
        ),
        CheckConstraint("web_port > 0 AND web_port <= 65535", name="ck_olt_web_port"),
        Index("ix_olts_group_status", "group", "status"),
        UniqueConstraint("tenant_id", "name", name="uq_olts_tenant_name"),
        UniqueConstraint("tenant_id", "ip_address", name="uq_olts_tenant_ip"),
    )

    def __repr__(self) -> str:
        return f"<OLT {self.name} ({self.ip_address}) {self.status}>"


class PON(TimestampMixin, TenantMixin, Base):
    __tablename__ = "pons"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="CASCADE"), nullable=False
    )
    slot: Mapped[int] = mapped_column(Integer, nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[PortStatus] = mapped_column(
        _enum(PortStatus, "port_status"), default=PortStatus.OFFLINE, nullable=False
    )
    total_onu: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    online_onu: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    offline_onu: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    low_rx_onu: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    traffic_in_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    traffic_out_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    olt: Mapped[OLT] = relationship(back_populates="pons")
    onus: Mapped[list[ONU]] = relationship(
        back_populates="pon", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("olt_id", "slot", "port", name="uq_pon_olt_slot_port"),
    )

    @property
    def label(self) -> str:
        """Label PON gaya CLI HSGQ, mis. "0/1"."""
        return f"{self.slot}/{self.port}"

    def __repr__(self) -> str:
        return f"<PON {self.label} olt={self.olt_id}>"


class ONU(TimestampMixin, TenantMixin, Base):
    __tablename__ = "onus"

    id: Mapped[uuid.UUID] = _uuid_pk()
    pon_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("pons.id", ondelete="CASCADE"), nullable=False
    )
    # Index ONU di dalam PON (bukan PK global).
    onu_id: Mapped[int] = mapped_column(Integer, nullable=False)
    serial_number: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str | None] = mapped_column(String(120))

    status: Mapped[DeviceStatus] = mapped_column(
        _enum(DeviceStatus, "device_status"), default=DeviceStatus.UNKNOWN, nullable=False
    )
    # Sisi ONU (diukur ONU).
    rx_power: Mapped[float | None] = mapped_column(Float)
    tx_power: Mapped[float | None] = mapped_column(Float)
    # Sisi OLT (diukur OLT untuk arah upstream) — buat isolasi arah gangguan.
    olt_rx_power: Mapped[float | None] = mapped_column(Float)
    olt_tx_power: Mapped[float | None] = mapped_column(Float)
    distance: Mapped[float | None] = mapped_column(Float)  # meter
    traffic_in_mbps: Mapped[float | None] = mapped_column(Float)
    traffic_out_mbps: Mapped[float | None] = mapped_column(Float)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Terakhir terlihat di snapshot live OLT (online ATAU offline) — ditulis
    # poller tiap siklus untuk SETIAP ONU yang ada di snapshot (sekali jalan,
    # 4 Des 2026). Dipakai deleter pruning untuk menemukan baris stale TANPA
    # fetch live kedua: kandidat = last_seen_live lebih tua dari ambang
    # (1 jam). Berbeda dari last_seen (= terakhir ONLINE). ONU
    # offline-tapi-terdaftar ADA di snapshot (sebagai offline) ->
    # last_seen_live-nya fresh -> BUKAN kandidat. Kolom ditambah migrasi
    # 20261204_1f824f7665b8 (backfill now(), BUKAN dari last_seen).
    last_seen_live: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Alasan disconnect episode terakhir (dying_gasp / laser_out / ...),
    # ditulis poller tiap siklus dari deregister_reason snapshot. NULL saat
    # ONU online (penyebab putus tidak berlaku lagi) atau saat collector
    # tidak tahu alasannya. Kolom ditambah migrasi 20261119_9d14e2b7c621.
    disconnect_reason: Mapped[str | None] = mapped_column(String(120))

    pon: Mapped[PON] = relationship(back_populates="onus")
    optical_history: Mapped[list[ONUOpticalHistory]] = relationship(
        back_populates="onu", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("pon_id", "onu_id", name="uq_onu_pon_onuid"),
        # Worst-ONU ranking: Rx terburuk lebih dulu, NULL dibuang di query.
        Index("ix_onus_rx_power", "rx_power"),
        Index("ix_onus_pon_status", "pon_id", "status"),
        # Deleter pruning sekali jalan: kandidat per OLT via last_seen_live.
        Index("ix_onus_pon_last_seen_live", "pon_id", "last_seen_live"),
    )

    def __repr__(self) -> str:
        return f"<ONU {self.serial_number or self.onu_id} rx={self.rx_power}>"


class ONUOpticalHistory(TenantMixin, Base):
    """Time-series Rx/Tx per ONU untuk grafik tren."""

    __tablename__ = "onu_optical_history"

    id: Mapped[uuid.UUID] = _uuid_pk()
    onu_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="CASCADE"), nullable=False
    )
    rx_power: Mapped[float | None] = mapped_column(Float)
    tx_power: Mapped[float | None] = mapped_column(Float)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    onu: Mapped[ONU] = relationship(back_populates="optical_history")

    __table_args__ = (Index("ix_onu_history_onu_ts", "onu_id", "timestamp"),)


class OnuRxDaily(TenantMixin, Base):
    """Rollup harian median Rx per ONU — input watchlist "Sinyal Melemah".

    Diisi inkremental (1-2 hari terakhir) oleh app/services/rx_prediction.py
    dari onu_optical_history; backfill awal dari tabel scratch tmp_rx_daily.
    Satu baris per (onu_id, day). rx_med NULL tidak mungkin terjadi di
    praktik (rollup hanya menghitung hari dengan sampel Rx), tapi kolom
    dibiarkan nullable supaya konsisten dengan sumbernya.
    """

    __tablename__ = "onu_rx_daily"

    id: Mapped[uuid.UUID] = _uuid_pk()
    onu_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    rx_med: Mapped[float | None] = mapped_column(Float)
    rx_min: Mapped[float | None] = mapped_column(Float)
    rx_max: Mapped[float | None] = mapped_column(Float)
    n_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("onu_id", "day", name="uq_onu_rx_daily_onu_day"),
        Index("ix_onu_rx_daily_onu_day", "onu_id", "day"),
    )


class OnuRxPrediction(TenantMixin, Base):
    """Satu baris per ONU di watchlist "Sinyal Melemah".

    BUKAN prediksi LOS — backtest 2 Des 2026 membuktikan tren Rx tidak
    memprediksi LOS. Baris ini hanya menandai sinyal yang melemah (slope
    OLS 7 hari + Rx sekarang + proyeksi tembus -27 dBm "jika tren
    berlanjut") supaya NOC cek fiber/konektor. Baris dihapus saat ONU
    pulih / offline / kekurangan data. notified_at + last_notified_risk
    adalah dedupe notifikasi Telegram (satu pesan per episode / kenaikan
    risiko).
    """

    __tablename__ = "onu_rx_prediction"

    id: Mapped[uuid.UUID] = _uuid_pk()
    onu_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("onus.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    current_rx: Mapped[float | None] = mapped_column(Float)
    slope_db_per_day: Mapped[float | None] = mapped_column(Float)
    projected_cross_date: Mapped[date | None] = mapped_column(Date)
    days_to_threshold: Mapped[float | None] = mapped_column(Float)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    data_days: Mapped[int] = mapped_column(Integer, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_notified_risk: Mapped[str | None] = mapped_column(String(16))

    __table_args__ = (
        Index("ix_onu_rx_prediction_risk_days", "risk_level", "days_to_threshold"),
    )


# --------------------------------------------------------------------------
# Traffic & uplink
# --------------------------------------------------------------------------


class UplinkPort(TimestampMixin, TenantMixin, Base):
    """Port uplink OLT (SFP+/QSFP) — dipakai kartu trafik di halaman OLT."""

    __tablename__ = "uplink_ports"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    type: Mapped[str] = mapped_column(String(40), default="SFP+", nullable=False)
    status: Mapped[PortStatus] = mapped_column(
        _enum(PortStatus, "port_status"), default=PortStatus.OFFLINE, nullable=False
    )
    speed_gbps: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    traffic_in_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    traffic_out_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    olt: Mapped[OLT] = relationship(back_populates="uplinks")

    __table_args__ = (UniqueConstraint("olt_id", "name", name="uq_uplink_olt_name"),)

    @property
    def utilization_percent(self) -> float:
        """Persen pemakaian arah tersibuk terhadap kapasitas port."""
        capacity_mbps = self.speed_gbps * 1000
        if capacity_mbps <= 0:
            return 0.0
        busiest = max(self.traffic_in_mbps, self.traffic_out_mbps)
        return round(min(busiest / capacity_mbps * 100, 100.0), 2)


class TrafficHistory(TenantMixin, Base):
    """Snapshot trafik per OLT. Agregat armada/grup = SUM lalu GROUP BY timestamp."""

    __tablename__ = "traffic_history"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="CASCADE"), nullable=False
    )
    traffic_in_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    traffic_out_mbps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_traffic_history_olt_ts", "olt_id", "timestamp"),)


class OnuTrafficDaily(TenantMixin, Base):
    """Akumulasi trafik per ONU per hari (untuk laporan GB per pelanggan).

    Satu baris per (onu_id, day). Diisi inkremental oleh scheduler di tiap
    siklus poll (satu bulk upsert per OLT): byte ditambah
    rate_saat_ini x selang_sejak_sampel_terakhir — hanya kalau selang
    1..600 detik (lebih dari itu dianggap jeda polling, bukan trafik).
    Sampel pertama suatu hari menyumbang 0 byte (belum ada selang). Karena
    itu GB hari pertama pengumpulan (2 Des 2026) dan hari-hari dengan
    polling terputus bersifat PARSIAL — API/UI menampilkannya sebagai
    estimasi + cakupan data, bukan angka billing.

    day = tanggal WIB. bytes_in = dari pelanggan ke OLT (UPLOAD pelanggan),
    bytes_out = dari OLT ke pelanggan (DOWNLOAD pelanggan). rate_*_mbps =
    rate terakhir yang terukur (pembawa perhitungan + info live).
    """

    __tablename__ = "onu_traffic_daily"

    id: Mapped[uuid.UUID] = _uuid_pk()
    onu_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    bytes_in: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    bytes_out: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_sample_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sample_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rate_in_mbps: Mapped[float | None] = mapped_column(Float)
    rate_out_mbps: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("onu_id", "day", name="uq_onu_traffic_daily_onu_day"),
        Index("ix_onu_traffic_daily_onu_day", "onu_id", "day"),
        Index("ix_onu_traffic_daily_day", "day"),
    )


# --------------------------------------------------------------------------
# Alarm & logging
# --------------------------------------------------------------------------


class Alarm(TenantMixin, Base):
    __tablename__ = "alarms"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="CASCADE")
    )
    pon_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("pons.id", ondelete="CASCADE")
    )
    onu_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="CASCADE")
    )

    severity: Mapped[AlarmSeverity] = mapped_column(
        _enum(AlarmSeverity, "alarm_severity"), nullable=False
    )
    status: Mapped[AlarmStatus] = mapped_column(
        _enum(AlarmStatus, "alarm_status"), default=AlarmStatus.ACTIVE, nullable=False
    )
    type: Mapped[AlarmType] = mapped_column(_enum(AlarmType, "alarm_type"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    rx_power: Mapped[float | None] = mapped_column(Float)
    # Alasan disconnect episode ini (dying_gasp / laser_out / ...),
    # dari `show alarm-history` OLT. Kolom sudah ada di DB sejak awal.
    disconnect_reason: Mapped[str | None] = mapped_column(String(120))

    # Dedup: satu insiden = satu baris. Poll berulang menaikkan occurrence_count
    # dan menggeser last_seen_at, bukan menambah baris baru.
    fingerprint: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    sent_to_telegram: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[str | None] = mapped_column(String(64))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    olt: Mapped[OLT | None] = relationship()
    pon: Mapped[PON | None] = relationship()
    onu: Mapped[ONU | None] = relationship()

    __table_args__ = (
        Index("ix_alarms_status_created", "status", "created_at"),
        Index("ix_alarms_severity_status", "severity", "status"),
        # Dedup hanya berlaku untuk insiden yang masih terbuka; insiden lama yang
        # sudah closed boleh punya fingerprint sama saat gangguan terulang.
        Index(
            "uq_alarm_open_fingerprint",
            "fingerprint",
            unique=True,
            postgresql_where=text("status <> 'closed'"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Alarm {self.severity}/{self.type} {self.status}>"


class PollingLog(TenantMixin, Base):
    __tablename__ = "polling_logs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="CASCADE"), nullable=False
    )
    protocol: Mapped[PollingProtocol] = mapped_column(
        _enum(PollingProtocol, "polling_protocol"), nullable=False
    )
    status: Mapped[PollingStatus] = mapped_column(
        _enum(PollingStatus, "polling_status"), nullable=False
    )
    error_msg: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[float | None] = mapped_column(Float)  # detik
    onu_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_polling_logs_olt_created", "olt_id", "created_at"),)


class AutoNamingAudit(TenantMixin, Base):
    """Audit trail for ONU auto-naming renames — one row per rename attempt.

    Written best-effort by the poller (app/services/auto_naming.py) after
    each OLT save. ``olt_name`` / ``olt_ip`` are denormalized so rows
    survive OLT deletion (the FK is ON DELETE SET NULL).
    ``reconstructed`` is true only for rows backfilled from a lost cycle
    report (cycle 1, 30 Nov 2026); the pilot rows are authoritative.
    """

    __tablename__ = "auto_naming_audit"

    id: Mapped[uuid.UUID] = _uuid_pk()
    cycle_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="SET NULL")
    )
    olt_name: Mapped[str] = mapped_column(String(128), nullable=False)
    olt_ip: Mapped[str] = mapped_column(String(64), nullable=False)
    pon_label: Mapped[str] = mapped_column(String(16), nullable=False)
    onu_id: Mapped[str] = mapped_column(String(16), nullable=False)
    onu_serial: Mapped[str | None] = mapped_column(String(64))
    old_name: Mapped[str | None] = mapped_column(Text)
    new_name: Mapped[str] = mapped_column(Text, nullable=False)
    # 'pppoe' | 'lci' | 'static-ip'
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    # 'renamed' | 'failed' | 'save_failed'
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    save_ok: Mapped[bool | None] = mapped_column(Boolean)
    save_code: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    reconstructed: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_auto_naming_audit_created_at", "created_at"),
        Index("ix_auto_naming_audit_olt_created", "olt_id", "created_at"),
    )


class OnuProvisioningPreset(TimestampMixin, TenantMixin, Base):
    """Preset provisioning ONU (Fase 2B #6 — adaptasi Authorization Presets
    SmartOLT ke HSGQ EPON).

    ``conditions`` JSONB: {pon: [1,2] | null, sn_pattern: str | null,
    onu_type: str | null, name_pattern: str | null}. Semua NULL = cocok ke
    semua ONU di OLT itu (UI menegaskan ini).
    ``template`` JSONB: {naming_pattern: str | null,
    speed_down_kbps: int | null, speed_up_kbps: int | null,
    vlan: int | null, zone: str | null}. Nilai NULL = jangan ubah.
    ``olt_id`` NULL = berlaku semua OLT. Satu preset default per OLT
    (partial unique index di migrasi untuk olt_id non-NULL + logika
    aplikasi untuk default global).
    """

    __tablename__ = "onu_provisioning_presets"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="SET NULL")
    )
    conditions: Mapped[dict] = mapped_column(
        JSON, server_default=text("'{}'::jsonb"), nullable=False
    )
    template: Mapped[dict] = mapped_column(
        JSON, server_default=text("'{}'::jsonb"), nullable=False
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_provisioning_preset_tenant_name"),
        Index("ix_provisioning_preset_olt_created", "olt_id", "created_at"),
    )


class OnuProvisioningAudit(TenantMixin, Base):
    """Audit trail provisioning ONU — satu baris per aksi.

    ``action``: apply_preset / reboot / set_speed / set_vlan / rename.
    ``result``: applied / failed / skipped / dry_run / failed-verify.
    ``detail`` JSONB: perintah CLI yang dijalankan + nilai sebelum/sesudah.
    FK preset/olt/onu ON DELETE SET NULL supaya riwayat bertahan kalau
    objeknya dihapus; pon_label/onu_index/onu_name didenormalisasi agar
    baris tetap terbaca.
    """

    __tablename__ = "onu_provisioning_audit"

    id: Mapped[uuid.UUID] = _uuid_pk()
    preset_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("onu_provisioning_presets.id", ondelete="SET NULL"),
    )
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="SET NULL")
    )
    onu_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="SET NULL")
    )
    pon_label: Mapped[str | None] = mapped_column(String(16))
    onu_index: Mapped[int | None] = mapped_column(Integer)
    onu_name: Mapped[str | None] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    performed_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_provisioning_audit_created_at", "created_at"),
        Index("ix_provisioning_audit_olt_created", "olt_id", "created_at"),
        Index("ix_provisioning_audit_preset_created", "preset_id", "created_at"),
    )


# --------------------------------------------------------------------------
# Settings (singleton) & user
# --------------------------------------------------------------------------


class Threshold(TimestampMixin, TenantMixin, Base):
    """Ambang batas Rx (dBm). Singleton: baris is_active=True yang dipakai."""

    __tablename__ = "thresholds"

    id: Mapped[uuid.UUID] = _uuid_pk()
    normal_min: Mapped[float] = mapped_column(Float, default=-25.0, nullable=False)
    warning_min: Mapped[float] = mapped_column(Float, default=-27.0, nullable=False)
    critical_min: Mapped[float] = mapped_column(Float, default=-30.0, nullable=False)
    very_critical_min: Mapped[float] = mapped_column(Float, default=-35.0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PollingInterval(TimestampMixin, TenantMixin, Base):
    """Interval polling per jenis metrik (detik)."""

    __tablename__ = "polling_intervals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    olt_status: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    pon_status: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    onu_status: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    optical_power: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    cpu_memory: Mapped[int] = mapped_column(Integer, default=120, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "olt_status >= 10 AND pon_status >= 10 AND onu_status >= 10 "
            "AND optical_power >= 10 AND cpu_memory >= 10",
            name="ck_polling_min_interval",
        ),
    )


class TelegramConfig(TimestampMixin, TenantMixin, Base):
    """Integrasi bot Telegram NOC. Singleton."""

    __tablename__ = "telegram_config"

    id: Mapped[uuid.UUID] = _uuid_pk()
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Ciphertext Fernet kalau CREDENTIAL_KEY diset.
    bot_token: Mapped[str | None] = mapped_column(Text)
    chat_id: Mapped[str | None] = mapped_column(String(64))
    thread_id: Mapped[str | None] = mapped_column(String(64))
    notify_on_critical: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_on_warning: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notify_on_recovery: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_on_olt_offline: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_test_status: Mapped[str | None] = mapped_column(String(20))
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutoNamingConfig(TimestampMixin, TenantMixin, Base):
    """Konfigurasi poller penamaan otomatis ONU. Singleton (satu baris).

    `enabled` adalah saklar utama (default mati — live rename butuh
    persetujuan eksplisit). `last_run_at`/`last_run_summary` diisi oleh
    scheduler loop setiap kali satu siklus selesai (atau gagal).
    """

    __tablename__ = "auto_naming_config"

    id: Mapped[uuid.UUID] = _uuid_pk()
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    max_per_olt: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_summary: Mapped[dict | None] = mapped_column(JSON)

    __table_args__ = (
        CheckConstraint(
            "interval_minutes >= 15 AND interval_minutes <= 1440 "
            "AND max_per_olt >= 1 AND max_per_olt <= 20",
            name="ck_auto_naming_limits",
        ),
    )


class User(TimestampMixin, TenantMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "username", name="uq_users_tenant_username"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    # Login SaaS pakai email unik global (keputusan 12 Des 2026). Nullable
    # Login email aktif sejak langkah 3; username unik per tenant.
    email: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        _enum(UserRole, "user_role"), default=UserRole.VIEWER, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<User {self.username} ({self.role})>"


# --- Pruning ONU otomatis (disisipkan sebelum __all__ di app/models/__init__.py) ---

class OnuPruningRun(TenantMixin, Base):
    """Satu siklus pruning (dry-run atau apply) — riwayat run.

    ``status``: running / completed / failed.
    ``mode``: manual (CLI) / scheduled (loop 6 jam) / api.
    ``summary`` JSONB: ringkasan per-OLT (kandidat, dihapus, skip, error).
    """

    __tablename__ = "onu_pruning_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    total_olts_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_candidates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_deleted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict | None] = mapped_column(JSON)

    audits: Mapped[list["OnuPruningAudit"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (Index("ix_pruning_runs_started", "started_at"),)


class OnuPruningAudit(TenantMixin, Base):
    """Satu baris per ONU yang DIHAPUS oleh pruning (apply saja).

    FK onu_id ON DELETE SET NULL (baris ONU sudah dihapus) — pon_label /
    onu_number / onu_name didenormalisasi agar baris tetap terbaca.
    ``backup_table``: tabel backup tempat baris ONU ini tersimpan
    (onus_prune_backup_YYYYMMDD).

    Baris PON hantu (bug #2, 4 Des 2026) juga dicatat di sini (tanpa
    migrasi): onu_id=None, onu_number=None, onu_name=None,
    onu_status="pon_ghost", pon_label="slot/port", last_seen=pon.last_poll,
    backup_table=pons_prune_backup_YYYYMMDD.
    """

    __tablename__ = "onu_pruning_audit"

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("onu_pruning_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="SET NULL")
    )
    onu_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="SET NULL")
    )
    pon_label: Mapped[str | None] = mapped_column(String(16))
    onu_number: Mapped[int | None] = mapped_column(Integer)
    onu_name: Mapped[str | None] = mapped_column(String(120))
    onu_status: Mapped[str | None] = mapped_column(String(20))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    backup_table: Mapped[str | None] = mapped_column(String(64))

    run: Mapped["OnuPruningRun"] = relationship(back_populates="audits")

    __table_args__ = (
        Index("ix_pruning_audit_run", "run_id"),
        Index("ix_pruning_audit_olt", "olt_id"),
    )

# --- Rekonsiliasi nama ONU dari web perangkat (disisipkan sebelum __all__ di app/models/__init__.py) ---


class OnuNameReconRun(TenantMixin, Base):
    """Satu siklus rekonsiliasi nama (dry-run atau apply) — riwayat run.

    Nama lengkap ONU dibaca dari web perangkat per-ONU (`/onumgmt?form=
    base-info`, BUKAN bulk `/onutable` — endpoint itu mengembalikan body
    kosong di semua HSGQ kecuali Ngawen, yang justru dikecualikan karena
    web-nya beku sejak 14 Nov 2026) lalu ditulis ke DB bila nama DB adalah
    prefix dari nama web dan nama web lebih panjang. Tidak ada write ke
    perangkat.

    ``status``: running / completed / failed.
    ``mode``: manual (CLI) / scheduled (loop 6 jam) / api.
    ``summary`` JSONB: ringkasan per-OLT (kandidat, di-update, skip, error).
    """

    __tablename__ = "onu_name_recon_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    total_olts_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_candidates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict | None] = mapped_column(JSON)

    audits: Mapped[list["OnuNameReconAudit"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (Index("ix_name_recon_runs_started", "started_at"),)


class OnuNameReconAudit(TenantMixin, Base):
    """Satu baris per ONU yang NAMANYA DI-UPDATE oleh rekonsiliasi (apply saja).

    FK onu_id SET NULL bila baris ONU kelak dihapus pruning — old_name /
    new_name didenormalisasi agar baris tetap terbaca. ``backup_table``:
    tabel backup tempat baris ONU (nama lama) tersimpan
    (onus_name_recon_backup_YYYYMMDD).
    """

    __tablename__ = "onu_name_recon_audit"

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("onu_name_recon_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    olt_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("olts.id", ondelete="SET NULL")
    )
    onu_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("onus.id", ondelete="SET NULL")
    )
    pon_label: Mapped[str | None] = mapped_column(String(16))
    onu_number: Mapped[int | None] = mapped_column(Integer)
    old_name: Mapped[str | None] = mapped_column(String(120))
    new_name: Mapped[str | None] = mapped_column(String(120))
    onu_status: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    backup_table: Mapped[str | None] = mapped_column(String(64))

    run: Mapped["OnuNameReconRun"] = relationship(back_populates="audits")

    __table_args__ = (
        Index("ix_name_recon_audit_run", "run_id"),
        Index("ix_name_recon_audit_olt", "olt_id"),
    )


# --- Toggle auto-apply terjadwal (disisipkan sebelum __all__ di app/models/__init__.py) ---


class AutoApplyConfig(TimestampMixin, TenantMixin, Base):
    """Saklar auto-apply loop terjadwal: rekonsiliasi nama + pruning. Singleton.

    Sumber kebenaran TUNGGAL sesudah seeding pertama. Baris dibuat saat
    pertama kali dibaca, dengan nilai awal dari env var (bila disetel) atau
    default kode (False = dry-run saja). Mengubah toggle di Settings
    memperbarui baris ini — tidak perlu restart backend, tidak perlu edit
    env var. Loop terjadwal membaca baris ini tiap siklus (bukan env var).

    Env var HANYA seed awal (sekali, saat baris belum ada):
    - ONU_NAME_RECON_AUTO_APPLY -> name_recon_auto_apply
    - ONU_PRUNE_AUTO_APPLY -> pruning_auto_apply
    Menghapus env var sesudah seeding TIDAK mengubah nilai DB.
    """

    __tablename__ = "auto_apply_config"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name_recon_auto_apply: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    pruning_auto_apply: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )


class SuperAdminAudit(Base):
    """Audit aksi panel super-admin (langkah 6) — platform-level.

    Sengaja BUKAN TenantMixin dan tidak di-RLS tenant: barisnya milik
    platform, target tenant dicatat di tenant_id nullable. Hanya
    super_admin yang bisa membaca lewat API. Detail JSON tidak boleh
    berisi password/secret.
    """

    __tablename__ = "super_admin_audit"

    id: Mapped[uuid.UUID] = _uuid_pk()
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_email: Mapped[str | None] = mapped_column(String(255))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_super_admin_audit_created_at", "created_at"),
        Index("ix_super_admin_audit_tenant_created", "tenant_id", "created_at"),
    )


# Index tenant_id (SaaS Tahap B langkah 1). Didefinisikan eksplisit di sini
# supaya nama index sama persis antara create_all (fresh install), migrasi
# Alembic (tabel kecil-menengah), dan script CONCURRENTLY (tabel besar:
# onu_optical_history, polling_logs, traffic_history, alarms).
Index("ix_olts_tenant_id", OLT.tenant_id)
Index("ix_pons_tenant_id", PON.tenant_id)
Index("ix_onus_tenant_id", ONU.tenant_id)
Index(
    "ix_onu_optical_history_tenant_onu_ts",
    ONUOpticalHistory.tenant_id,
    ONUOpticalHistory.onu_id,
    ONUOpticalHistory.timestamp,
)
Index("ix_onu_rx_daily_tenant_id", OnuRxDaily.tenant_id)
Index("ix_onu_rx_prediction_tenant_id", OnuRxPrediction.tenant_id)
Index("ix_uplink_ports_tenant_id", UplinkPort.tenant_id)
Index("ix_traffic_history_tenant_id", TrafficHistory.tenant_id)
Index("ix_onu_traffic_daily_tenant_id", OnuTrafficDaily.tenant_id)
Index("ix_alarms_tenant_id", Alarm.tenant_id)
Index("ix_polling_logs_tenant_id", PollingLog.tenant_id)
Index("ix_auto_naming_audit_tenant_id", AutoNamingAudit.tenant_id)
Index("ix_onu_provisioning_presets_tenant_id", OnuProvisioningPreset.tenant_id)
Index("ix_onu_provisioning_audit_tenant_id", OnuProvisioningAudit.tenant_id)
Index("ix_thresholds_tenant_id", Threshold.tenant_id)
Index("ix_polling_intervals_tenant_id", PollingInterval.tenant_id)
Index("ix_telegram_config_tenant_id", TelegramConfig.tenant_id)
Index("ix_auto_naming_config_tenant_id", AutoNamingConfig.tenant_id)
Index("ix_users_tenant_id", User.tenant_id)
Index("ix_onu_pruning_runs_tenant_id", OnuPruningRun.tenant_id)
Index("ix_onu_pruning_audit_tenant_id", OnuPruningAudit.tenant_id)
Index("ix_onu_name_recon_runs_tenant_id", OnuNameReconRun.tenant_id)
Index("ix_onu_name_recon_audit_tenant_id", OnuNameReconAudit.tenant_id)
Index("ix_auto_apply_config_tenant_id", AutoApplyConfig.tenant_id)


__all__ = [
    "UNGROUPED",
    "DEFAULT_TENANT_ID",
    "Plan",
    "Tenant",
    "TenantStatus",
    "OLT",
    "PON",
    "ONU",
    "ONUOpticalHistory",
    "OnuRxDaily",
    "OnuRxPrediction",
    "UplinkPort",
    "TrafficHistory",
    "OnuTrafficDaily",
    "Alarm",
    "PollingLog",
    "Threshold",
    "PollingInterval",
    "TelegramConfig",
    "AutoNamingConfig",
    "User",
    "OnuPruningRun",
    "OnuPruningAudit",
    "OnuNameReconRun",
    "OnuNameReconAudit",
    "AutoApplyConfig",
    "DeviceStatus",
    "PortStatus",
    "AlarmSeverity",
    "AlarmStatus",
    "AlarmType",
    "PollingProtocol",
    "PollingStatus",
    "UserRole",
]
