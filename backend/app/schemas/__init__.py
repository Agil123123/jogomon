"""Schema Pydantic — kontrak API.

Sumber kebenaran bentuk response adalah tipe di `frontend/lib/mock-data.ts`.
Perubahan di sini harus dicerminkan di sana (dan sebaliknya), termasuk nama
field snake_case dan nullability-nya.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# --------------------------------------------------------------------------
# Primitives
# --------------------------------------------------------------------------

DeviceStatusStr = Literal["online", "offline", "unknown"]
PortStatusStr = Literal["online", "offline", "standby"]
SeverityStr = Literal["critical", "warning", "info"]
AlarmStatusStr = Literal["active", "acknowledged", "closed"]
AlarmTypeStr = Literal["los", "high_attenuation", "olt_unreachable", "laser_out"]
RoleStr = Literal["admin", "viewer", "super_admin"]
# Role yang boleh dibuat lewat API manajemen user tenant — super_admin
# hanya lewat script server (langkah 6), tidak pernah dari API.
TenantRoleStr = Literal["admin", "viewer"]
OpticalClass = Literal["normal", "warning", "critical", "very_critical"]

Dbm = Annotated[float, Field(ge=-60, le=20)]
"""Daya optik dalam dBm. Batas longgar untuk menolak nilai sensor yang jelas ngawur."""


class ORMModel(BaseModel):
    """Base untuk schema yang dibangun dari objek SQLAlchemy."""

    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=255)  # username ATAU email
    password: str = Field(min_length=1, max_length=200)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


class UserOut(ORMModel):
    id: uuid.UUID
    username: str
    email: str | None = None
    role: RoleStr
    # Diisi /auth/me + login-as bila sesi ini hasil impersonasi support.
    impersonated_by: str | None = None


class UserCreate(BaseModel):
    """Buat pengguna baru (admin only)."""

    username: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=8, max_length=200)
    role: TenantRoleStr = "viewer"


class UserListOut(UserOut):
    """Baris daftar pengguna — tanpa hash password."""

    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------


class KPIOut(BaseModel):
    total_olt: int
    online_olt: int
    offline_olt: int
    total_onu: int
    online_onu: int
    offline_onu: int
    unknown_onu: int = 0
    active_alarms: int
    critical_alarms: int
    optical_health_percent: float
    total_traffic_in_mbps: float
    total_traffic_out_mbps: float
    total_traffic_mbps: float


class OpticalSummaryOut(BaseModel):
    normal: int = 0
    warning: int = 0
    critical: int = 0
    very_critical: int = 0


class RxDistributionOut(BaseModel):
    range: str
    count: int
    classification: OpticalClass


class WorstONUOut(BaseModel):
    id: uuid.UUID
    serial_number: str
    name: str | None = None
    rx_power: float
    olt_name: str
    pon_label: str
    status: str
    # Trafik per-ONU tidak pernah dikumpulkan kolektor (kolom ONU selalu
    # NULL) — "0 Mbps" sebelumnya adalah angka palsu. Yang ditampilkan
    # adalah Tx power ONU (terukur dari OLT).
    tx_power: float | None = None


class PollingLogOut(ORMModel):
    id: uuid.UUID
    olt_id: uuid.UUID
    olt_name: str
    ip_address: str
    protocol: str
    status: str
    error_msg: str | None = None
    duration: float | None = None
    onu_count: int | None = None
    created_at: datetime


class AutoNamingAuditOut(ORMModel):
    """One auto-naming rename attempt (see app/models.AutoNamingAudit)."""

    id: uuid.UUID
    cycle_started_at: datetime
    olt_id: uuid.UUID | None = None
    olt_name: str
    olt_ip: str
    pon_label: str
    onu_id: str
    onu_serial: str | None = None
    old_name: str | None = None
    new_name: str
    source: str
    status: str
    save_ok: bool | None = None
    save_code: int | None = None
    error: str | None = None
    reconstructed: bool
    created_at: datetime


class RxPredictionOut(BaseModel):
    """Satu baris watchlist "Sinyal Melemah".

    BUKAN prediksi LOS — proyeksi tanggal tembus -27 dBm dihitung "jika
    tren berlanjut" (backtest 2 Des 2026: tren Rx tidak memprediksi LOS).
    """

    onu_id: uuid.UUID
    onu_name: str | None = None
    olt_name: str
    olt_ip: str
    pon_label: str
    current_rx: float | None = None
    slope_db_per_day: float | None = None
    projected_cross_date: date | None = None
    days_to_threshold: float | None = None
    risk_level: str
    data_days: int
    computed_at: datetime


class SlaPeriodOut(BaseModel):
    """Periode laporan SLA. `start`/`end` dalam UTC (ISO); bulan kalender
    batasnya dihitung dalam WIB."""

    start: datetime
    end: datetime
    label: str
    days: float


class SlaFleetOut(BaseModel):
    """Ringkasan fleet untuk satu periode. `uptime_pct` = 1 - downtime /
    (jumlah ONU x panjang periode). MTTR = waktu sampai CLOSE (pulih),
    bukan sampai ACK; mean dan median dilaporkan karena distribusinya
    miring (kebanyakan insiden cuma flap ~2 menit). `uptime_pct` = None
    bila periode seluruhnya sebelum baseline reset SLA (2 Des 2026)
    — tidak ada data, bukan 0% atau 100%."""

    onu_count: int
    downtime_seconds: float
    downtime_hours: float
    uptime_pct: float | None = None
    uptime_pct_excl_olt_down: float | None = None
    downtime_hours_excl_olt_down: float | None = None
    incidents: int  # jumlah insiden LOS yang dialami semua ONU (PON/OLT dihitung per ONU)
    incidents_los: int  # baris alarm LOS (satu baris = satu insiden)
    incidents_olt_unreachable: int
    incidents_high_attenuation: int
    active_los: int  # alarm LOS yang masih open
    mttr_los_mean_min: float | None = None
    mttr_los_median_min: float | None = None
    mttr_los_closed_count: int = 0
    mttr_olt_unreachable_mean_min: float | None = None
    mttr_olt_unreachable_median_min: float | None = None
    mttr_olt_unreachable_closed_count: int = 0
    degraded_hours: float = 0.0  # high_attenuation — bukan downtime
    degraded_seconds: float = 0.0


class SlaByAreaOut(BaseModel):
    area: str
    onu_count: int
    downtime_seconds: float
    downtime_hours: float
    uptime_pct: float
    uptime_pct_excl_olt_down: float | None = None
    incidents: int


class SlaByOltOut(BaseModel):
    olt_id: uuid.UUID
    olt_name: str
    olt_ip: str
    group: str
    onu_count: int
    downtime_seconds: float
    downtime_hours: float
    uptime_pct: float
    uptime_pct_excl_olt_down: float | None = None
    incidents: int


class SlaByPonOut(BaseModel):
    pon_id: uuid.UUID
    pon_label: str
    olt_name: str
    olt_ip: str
    group: str
    onu_count: int
    downtime_seconds: float
    downtime_hours: float
    uptime_pct: float
    incidents: int


class SlaWorstOnuOut(BaseModel):
    """ONU dengan downtime terbanyak (uptime terendah). `likely_idle` =
    downtime >= 90% periode — kemungkinan port belum dipakai / ONU sudah
    tidak terpakai, bukan pelanggan yang komplain."""

    onu_id: uuid.UUID
    onu_index: int
    onu_name: str | None = None
    status: str
    olt_id: uuid.UUID
    olt_name: str
    olt_ip: str
    pon_label: str
    group: str
    uptime_pct: float
    downtime_seconds: float
    downtime_hours: float
    incidents: int
    top_reason: str | None = None
    likely_idle: bool = False


class SlaByReasonOut(BaseModel):
    """Downtime + insiden per penyebab putus. `(tanpa alasan tercatat)` =
    alarm dari sebelum wiring disconnect_reason (25 Nov 2026). Dua baris
    terakhir (`pon_down`, `olt_unreachable`) adalah downtime yang hanya
    tercatat di alarm level-PON/OLT (tanpa alasan per-ONU) — supaya jumlah
    breakdown = total downtime fleet."""

    reason: str
    incidents: int
    downtime_seconds: float
    downtime_hours: float


class SlaResponse(BaseModel):
    period: SlaPeriodOut
    fleet: SlaFleetOut
    by_area: list[SlaByAreaOut]
    by_olt: list[SlaByOltOut]
    by_pon: list[SlaByPonOut]
    worst_onu: list[SlaWorstOnuOut]
    by_reason: list[SlaByReasonOut]
    notes: list[str]


# --------------------------------------------------------------------------
# Trafik per pelanggan (GB) — dari `onu_traffic_daily`
# --------------------------------------------------------------------------


class TrafficPeriodOut(BaseModel):
    """Periode laporan trafik. `start`/`end` dalam UTC (ISO); `day` dihitung
    dalam WIB (tanggal pengumpulan)."""

    start: datetime
    end: datetime
    label: str
    days: float


class TrafficFleetOut(BaseModel):
    """Ringkasan fleet. download = OLT -> ONU (yang diunduh pelanggan),
    upload = ONU -> OLT. GB desimal (1 GB = 1.000.000.000 byte), estimasi
    dari sampel polling ~140 detik — bukan angka billing."""

    download_gb: float
    upload_gb: float
    total_gb: float
    customers_with_data: int
    total_customers: int
    avg_gb_per_customer: float
    coverage_first: datetime | None = None
    coverage_last: datetime | None = None
    data_since: str = "2 Des 2026"


class TrafficByAreaOut(BaseModel):
    area: str
    download_gb: float
    upload_gb: float
    total_gb: float
    customers_with_data: int
    total_customers: int


class TrafficByOltOut(BaseModel):
    olt_id: uuid.UUID
    olt_name: str
    olt_ip: str
    group: str
    download_gb: float
    upload_gb: float
    total_gb: float
    customers_with_data: int
    total_customers: int


class TrafficTopTalkerOut(BaseModel):
    """Pelanggan dengan GB terbanyak. `rate_*_mbps` = rate live terakhir
    dari `onus` (bukan rata-rata periode)."""

    onu_id: uuid.UUID
    onu_index: int
    onu_name: str | None = None
    status: str
    olt_id: uuid.UUID
    olt_name: str
    olt_ip: str
    pon_label: str
    group: str
    download_gb: float
    upload_gb: float
    total_gb: float
    rate_in_mbps: float | None = None
    rate_out_mbps: float | None = None


class TrafficDailyPointOut(BaseModel):
    day: date
    download_gb: float
    upload_gb: float
    total_gb: float


class TrafficResponse(BaseModel):
    period: TrafficPeriodOut
    fleet: TrafficFleetOut
    by_area: list[TrafficByAreaOut]
    by_olt: list[TrafficByOltOut]
    top_talkers: list[TrafficTopTalkerOut]
    daily: list[TrafficDailyPointOut]
    notes: list[str]


class TrafficHistoryPointOut(BaseModel):
    """Titik grafik trafik. Satuan Gbps (chart frontend memakai Gbps)."""

    time: str
    traffic_in_gbps: float
    traffic_out_gbps: float
    total_gbps: float


class OLTGroupSummaryOut(BaseModel):
    group: str
    total_olt: int
    online_olt: int
    offline_olt: int
    total_onu: int
    online_onu: int
    offline_onu: int
    unknown_onu: int = 0
    low_rx_onu: int
    active_alarms: int
    traffic_in_mbps: float
    traffic_out_mbps: float


# --------------------------------------------------------------------------
# OLT / PON / ONU
# --------------------------------------------------------------------------


class OLTSummaryOut(ORMModel):
    id: uuid.UUID
    name: str
    vendor: str
    group: str
    ip_address: str
    status: DeviceStatusStr
    total_onu: int = 0
    online_onu: int = 0
    offline_onu: int = 0
    unknown_onu: int = 0
    low_rx_onu: int = 0
    cpu_usage: float | None = None
    memory_usage: float | None = None
    temperature: float | None = None
    uptime: int | None = None
    last_poll: datetime | None = None
    pon_count: int = 0
    active_alarms: int = 0
    traffic_in_mbps: float = 0.0
    traffic_out_mbps: float = 0.0


class UplinkPortOut(ORMModel):
    id: uuid.UUID
    name: str
    type: str
    status: PortStatusStr
    speed_gbps: float
    traffic_in_mbps: float
    traffic_out_mbps: float
    utilization_percent: float


class PONDetailOut(ORMModel):
    id: uuid.UUID
    olt_id: uuid.UUID
    slot: int
    port: int
    status: PortStatusStr
    total_onu: int
    online_onu: int
    offline_onu: int
    low_rx_onu: int
    last_poll: datetime | None = None
    traffic_in_mbps: float
    traffic_out_mbps: float
    # Blocker 1 (4 Des 2026): True bila PON ini punya data trafik per-ONU
    # (ada ONU dengan traffic_in/out tidak NULL — HSGQ via SNMP). False
    # untuk vendor tanpa counter per-ONU (VSOL/HIOSO/C-Data/G02ID): UI
    # menampilkan "—" (tidak tersedia), BUKAN "0 Mbps" yang menyesatkan.
    # Data-driven (bukan dari vendor) — dihitung api/olts.py dari tabel ONU.
    traffic_available: bool = False


class OLTDetailOut(OLTSummaryOut):
    ssh_enabled: bool
    snmp_enabled: bool
    ssh_port: int
    snmp_port: int
    firmware: str | None = None
    description: str | None = None
    last_error: str | None = None
    # A3 (Remote OLT, Opsi A): info akses perangkat untuk kartu
    # "Akses Perangkat" di halaman detail OLT (link web + SSH).
    # ssh_username ditampilkan (bukan rahasia); password TIDAK PERNAH
    # dikembalikan API (jangan tambahkan field password di sini).
    web_enabled: bool = False
    web_port: int = 80
    telnet_enabled: bool = False
    telnet_port: int = 23
    ssh_username: str | None = None
    uplinks: list[UplinkPortOut] = Field(default_factory=list)
    traffic_history: list[TrafficHistoryPointOut] = Field(default_factory=list)
    pons: list[PONDetailOut] = Field(default_factory=list)


class ONUDetailOut(ORMModel):
    id: uuid.UUID
    pon_id: uuid.UUID
    # String di kontrak frontend walaupun disimpan integer di DB.
    onu_id: str
    serial_number: str | None = None
    name: str | None = None
    status: DeviceStatusStr
    rx_power: float | None = None
    tx_power: float | None = None
    olt_rx_power: float | None = None
    olt_tx_power: float | None = None
    distance: float | None = None
    last_seen: datetime | None = None
    traffic_in_mbps: float | None = None
    traffic_out_mbps: float | None = None
    # Alasan disconnect episode terakhir (kolom ONU, ditulis poller tiap
    # siklus; fallback ke alarm LOS yang masih open kalau kolomnya kosong).
    disconnect_reason: str | None = None
    # Sinyal stale (bug #3, 4 Des 2026): terakhir ONU muncul di snapshot
    # live OLT (status APA PUN — online/offline/UNKNOWN), ditulis poller
    # tiap siklus (kolom `onus.last_seen_live`, sekali jalan). JANGAN
    # dikacaukan dengan `last_seen` (= terakhir terlihat ONLINE).
    last_seen_live: datetime | None = None
    # True bila ONU sudah tidak terlihat di snapshot live lebih lama dari
    # ambang pruning (1 jam — sama dengan `LAST_SEEN_THRESHOLD_HOURS` di
    # app.services.onu_pruning). Baris seperti ini akan dihapus otomatis
    # oleh deleter pruning bila tetap tidak muncul; frontend menandainya
    # dengan badge supaya selisih header-vs-daftar terlihat penyebabnya.
    is_stale: bool = False
    # Polish #20 (4 Des 2026): nomor ONU (string) dari baris LIVE yang
    # memakai serial yang sama di PON yang sama — hanya diisi bila baris
    # ini STALE dan ada baris segar lain dengan serial yang sama (duplikat
    # karena ONU terdaftar ulang dengan nomor berbeda; upsert berkey
    # (pon_id, onu_id) tidak menggabungkan keduanya). None bila tidak ada
    # duplikat. Frontend menampilkan "Duplikat serial ONU <n>".
    duplicate_of_onu_id: str | None = None

    @field_validator("onu_id", mode="before")
    @classmethod
    def _stringify(cls, v: Any) -> Any:
        return str(v) if isinstance(v, int) else v


class ONUHistoryOut(ORMModel):
    timestamp: datetime
    rx_power: float | None = None
    tx_power: float | None = None


class OLTCreate(BaseModel):
    """Provision OLT baru. Kredensial dienkripsi sebelum disimpan."""

    name: str = Field(min_length=1, max_length=100)
    vendor: str = Field(default="HSGQ-E04MID", max_length=50)
    group: str = Field(default="Ungrouped", max_length=80)
    ip_address: str = Field(min_length=7, max_length=45)
    description: str | None = None

    ssh_enabled: bool = True
    ssh_username: str | None = Field(default=None, max_length=64)
    ssh_password: str | None = None
    ssh_port: int = Field(default=22, ge=1, le=65535)

    # Telnet memakai kredensial SSH yang sama (ssh_username/ssh_password).
    telnet_enabled: bool = False
    telnet_port: int = Field(default=23, ge=1, le=65535)

    # Web API memakai kredensial SENDIRI (mis. C-Data admin/admin).
    web_enabled: bool = False
    web_username: str | None = Field(default=None, max_length=64)
    web_password: str | None = None
    web_port: int = Field(default=80, ge=1, le=65535)

    snmp_enabled: bool = True
    snmp_version: str = Field(default="v2c", max_length=10)
    snmp_community: str | None = None
    snmp_port: int = Field(default=161, ge=1, le=65535)

    @field_validator("group", mode="before")
    @classmethod
    def _default_group(cls, v: Any) -> Any:
        """Grup kosong dari form disimpan sebagai "Ungrouped", bukan string kosong."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return "Ungrouped"
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _need_one_protocol(self) -> OLTCreate:
        if not (
            self.ssh_enabled or self.snmp_enabled or self.telnet_enabled or self.web_enabled
        ):
            raise ValueError("Minimal satu protokol (SSH, Telnet, Web, atau SNMP) harus aktif")
        if (self.ssh_enabled or self.telnet_enabled) and not self.ssh_username:
            raise ValueError("ssh_username wajib kalau SSH/Telnet diaktifkan")
        if self.snmp_enabled and not self.snmp_community:
            raise ValueError("snmp_community wajib kalau SNMP diaktifkan")
        if self.web_enabled and not self.web_username:
            raise ValueError("web_username wajib kalau Web diaktifkan")
        if self.web_enabled and not self.web_password:
            raise ValueError("web_password wajib kalau Web diaktifkan")
        return self


class OltTestConnectionRequest(BaseModel):
    """Tes koneksi wizard "Tambah OLT" — read-only, tidak menyimpan apa pun.

    `password` adalah password SSH/Telnet/Web, atau community string untuk
    SNMP. Tidak pernah di-log dan tidak pernah disimpan.
    """

    ip_address: str = Field(min_length=7, max_length=45)
    protocol: Literal["ssh", "telnet", "web", "snmp"] = "ssh"
    port: int = Field(default=22, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=64)
    password: str | None = None

    @field_validator("ip_address")
    @classmethod
    def _valid_ip(cls, v: str) -> str:
        import ipaddress

        try:
            ipaddress.ip_address(v.strip())
        except ValueError:
            raise ValueError("Alamat IP tidak valid") from None
        return v.strip()


class OltTestConnectionResult(BaseModel):
    """Hasil probe identifikasi."""

    reachable: bool
    protocol: str
    vendor_hint: str | None = None
    firmware: str | None = None
    model: str | None = None
    collector_supported: bool = False
    error: str | None = None


class OLTUpdate(BaseModel):
    """Partial update — field yang tidak dikirim tidak diubah (merge, bukan replace)."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    vendor: str | None = Field(default=None, max_length=50)
    group: str | None = Field(default=None, max_length=80)
    ip_address: str | None = Field(default=None, max_length=45)
    description: str | None = None
    ssh_enabled: bool | None = None
    ssh_username: str | None = Field(default=None, max_length=64)
    ssh_password: str | None = None
    ssh_port: int | None = Field(default=None, ge=1, le=65535)
    telnet_enabled: bool | None = None
    telnet_port: int | None = Field(default=None, ge=1, le=65535)
    web_enabled: bool | None = None
    web_username: str | None = Field(default=None, max_length=64)
    web_password: str | None = None
    web_port: int | None = Field(default=None, ge=1, le=65535)
    snmp_enabled: bool | None = None
    snmp_version: str | None = Field(default=None, max_length=10)
    snmp_community: str | None = None
    snmp_port: int | None = Field(default=None, ge=1, le=65535)


# --------------------------------------------------------------------------
# Alarm
# --------------------------------------------------------------------------


class AlarmOut(BaseModel):
    id: uuid.UUID
    olt_id: uuid.UUID | None = None
    olt_name: str = "—"
    pon_id: uuid.UUID | None = None
    pon_label: str | None = None
    onu_id: uuid.UUID | None = None
    onu_serial: str | None = None
    onu_name: str | None = None
    severity: SeverityStr
    status: AlarmStatusStr
    type: AlarmTypeStr
    message: str
    rx_power: float | None = None
    disconnect_reason: str | None = None
    created_at: datetime
    acknowledged_at: datetime | None = None
    closed_at: datetime | None = None
    sent_to_telegram: bool = False
    occurrence_count: int = 1
    last_seen_at: datetime | None = None


class AlarmSummaryOut(BaseModel):
    """Ringkasan alarm TANPA limit baris (blocker 5, 4 Des 2026).

    Dihitung COUNT(*) di DB — satu sumber kebenaran untuk "alarm aktif"
    di Dashboard (KPI) maupun halaman Alarm. Sebelum ini halaman Alarm
    menghitung dari `GET /alarms` (default limit 100 baris terbaru) dan
    mendapat 25, sementara Dashboard (COUNT) mendapat 221 — dua angka
    berbeda dengan label yang sama. `olt_names` = nama OLT yang punya
    alarm (status apa pun), untuk dropdown filter halaman Alarm.
    """

    active: int = 0
    critical: int = 0
    unacked: int = 0
    closed: int = 0
    olt_names: list[str] = []


class ActionResult(BaseModel):
    """Response generik untuk aksi yang tidak mengembalikan resource."""

    success: bool = True
    message: str


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


class ThresholdOut(ORMModel):
    id: uuid.UUID
    normal_min: float
    warning_min: float
    critical_min: float
    very_critical_min: float
    is_active: bool


class ThresholdUpdate(BaseModel):
    normal_min: Dbm | None = None
    warning_min: Dbm | None = None
    critical_min: Dbm | None = None
    very_critical_min: Dbm | None = None
    is_active: bool | None = None


class PollingIntervalOut(ORMModel):
    id: uuid.UUID
    olt_status: int
    pon_status: int
    onu_status: int
    optical_power: int
    cpu_memory: int


class PollingIntervalUpdate(BaseModel):
    # Batas bawah 10 detik: di bawah itu polling SSH/SNMP saling tumpang-tindih.
    olt_status: int | None = Field(default=None, ge=10, le=86400)
    pon_status: int | None = Field(default=None, ge=10, le=86400)
    onu_status: int | None = Field(default=None, ge=10, le=86400)
    optical_power: int | None = Field(default=None, ge=10, le=86400)
    cpu_memory: int | None = Field(default=None, ge=10, le=86400)


class TelegramConfigOut(ORMModel):
    id: uuid.UUID
    enabled: bool
    # Token dikirim ter-mask (•••1234); frontend cuma butuh indikasi "sudah diisi".
    bot_token: str | None = None
    chat_id: str | None = None
    thread_id: str | None = None
    notify_on_critical: bool
    notify_on_warning: bool
    notify_on_recovery: bool
    notify_on_olt_offline: bool
    last_test_status: str | None = None
    last_test_at: datetime | None = None


class TelegramConfigUpdate(BaseModel):
    enabled: bool | None = None
    bot_token: str | None = None
    chat_id: str | None = Field(default=None, max_length=64)
    thread_id: str | None = Field(default=None, max_length=64)
    notify_on_critical: bool | None = None
    notify_on_warning: bool | None = None
    notify_on_recovery: bool | None = None
    notify_on_olt_offline: bool | None = None

    @field_validator("bot_token", mode="before")
    @classmethod
    def _ignore_masked(cls, v: Any) -> Any:
        """Form yang di-submit ulang tanpa mengubah token mengirim balik nilai
        ter-mask. Perlakukan sebagai "jangan ubah"."""
        if isinstance(v, str) and "•" in v:
            return None
        return v


class AutoNamingSnapshotOut(BaseModel):
    """Satu region PPPoE: kesegaran snapshot (dibaca dari file, bukan DB)."""

    region: str
    fresh: bool
    error: str | None = None
    secrets: int = 0
    active: int = 0
    age_seconds: int | None = None
    fetched_at: str | None = None


class AutoNamingConfigOut(ORMModel):
    """Konfigurasi + status poller penamaan otomatis ONU.

    `snapshots` dan `save_broken_ips` dihitung saat request (bukan kolom DB),
    jadi endpoint membangun schema ini secara manual, bukan model_validate.
    """

    id: uuid.UUID
    enabled: bool
    interval_minutes: int
    max_per_olt: int
    last_run_at: datetime | None = None
    last_run_summary: dict[str, Any] | None = None
    snapshots: list[AutoNamingSnapshotOut] | None = None
    save_broken_ips: list[str] | None = None


class AutoNamingConfigUpdate(BaseModel):
    enabled: bool | None = None
    # Interval 15 mnt–24 jam; di bawah 15 mnt siklus (7-8 mnt) akan tumpang tindih.
    interval_minutes: int | None = Field(default=None, ge=15, le=1440)
    max_per_olt: int | None = Field(default=None, ge=1, le=20)


class AutoApplyLastRunOut(BaseModel):
    """Ringkasan run terakhir satu loop terjadwal (untuk status di Settings)."""

    id: uuid.UUID | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    dry_run: bool | None = None
    status: str | None = None
    total_updated: int | None = None  # rekonsiliasi: nama di-update
    total_deleted: int | None = None  # pruning: baris dihapus
    total_candidates: int | None = None
    error: str | None = None


class AutoApplyConfigOut(ORMModel):
    """Toggle auto-apply loop terjadwal + status run terakhir tiap loop.

    `last_*_run` dihitung saat request (bukan kolom DB), jadi endpoint
    membangun schema ini secara manual, bukan model_validate.
    """

    id: uuid.UUID
    name_recon_auto_apply: bool
    pruning_auto_apply: bool
    updated_at: datetime | None = None
    last_name_recon_run: AutoApplyLastRunOut | None = None
    last_pruning_run: AutoApplyLastRunOut | None = None


class AutoApplyConfigUpdate(BaseModel):
    name_recon_auto_apply: bool | None = None
    pruning_auto_apply: bool | None = None


# --------------------------------------------------------------------------
# WebSocket events
# --------------------------------------------------------------------------

WS_OLT_STATUS = "olt-status"
WS_ONU_STATUS = "onu-status"
WS_OPTICAL = "optical"
WS_ALARM = "alarm"
WS_KPI = "kpi"
WS_POLL_CYCLE = "poll-cycle"


class WSEvent(BaseModel):
    """Envelope broadcast. `group` diisi supaya klien bisa memfilter per site."""

    event: str
    group: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    ts: datetime = Field(default_factory=lambda: datetime.now().astimezone())


# --------------------------------------------------------------------------
# Provisioning ONU (Fase 2B #6 — Authorization Presets, HSGQ EPON)
# --------------------------------------------------------------------------
# Template diterjemahkan ke perintah CLI HSGQ (terverifikasi live 2 Des 2026):
#   speed_down_kbps -> port-rate-limit <port> egress cir <kbps>
#   speed_up_kbps   -> port-rate-limit <port> ingress bandwidth <kbps>
#   (rentang 128-1024000 kbps; 0 = tanpa batas, tapi template tidak memakai 0)
#   vlan            -> port-vlan <port> mode tag <vlan>
#   naming_pattern  -> name <nama> (+ description "<nama>")
# Port yang dipakai MVP = port 1 (GE utama pelanggan). Verifikasi sesudah
# tulis: show onu-info (nama) + show port-rate-limit + show port-vlan.


class PresetConditions(BaseModel):
    """Kondisi kecocokan preset (JSONB). Semua NULL = cocok ke semua ONU."""

    pon: list[int] | None = Field(default=None, description="Nomor PON (1-4), NULL = semua PON")
    sn_pattern: str | None = Field(default=None, max_length=64, description="Pola substring serial number (case-insensitive)")
    onu_type: str | None = Field(default=None, max_length=64, description="Tipe ONU (mis. 1ge3fe) — BELUM didukung di MVP, ditolak API (tipe belum tersimpan di DB)")
    name_pattern: str | None = Field(default=None, max_length=120, description="Pola substring nama ONU (case-insensitive)")


class PresetTemplate(BaseModel):
    """Template konfigurasi preset (JSONB). Nilai NULL = jangan ubah."""

    naming_pattern: str | None = Field(default=None, max_length=200, description="Pola nama, variabel {pppoe} {olt} {pon} {onu} {sn}; kosong = jangan ubah nama")
    speed_down_kbps: int | None = Field(default=None, ge=128, le=1024000, description="Download (kbps) -> egress cir")
    speed_up_kbps: int | None = Field(default=None, ge=128, le=1024000, description="Upload (kbps) -> ingress bandwidth")
    vlan: int | None = Field(default=None, ge=1, le=4094, description="VLAN ID -> mode tag")
    zone: str | None = Field(default=None, max_length=64, description="Zona (teks bebas, disimpan saja — belum dipakai peta fiber)")


class PresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    olt_id: uuid.UUID | None = Field(default=None, description="NULL = berlaku semua OLT")
    conditions: PresetConditions = Field(default_factory=PresetConditions)
    template: PresetTemplate = Field(default_factory=PresetTemplate)
    is_default: bool = False


class PresetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    olt_id: uuid.UUID | None = None
    conditions: PresetConditions | None = None
    template: PresetTemplate | None = None
    is_default: bool | None = None


class PresetOut(ORMModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    olt_id: uuid.UUID | None = None
    olt_name: str | None = None
    conditions: dict
    template: dict
    is_default: bool
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class MatchedOnuOut(BaseModel):
    """Satu ONU yang cocok dengan conditions preset (read-only, dari DB)."""

    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    serial_number: str | None = None
    name: str | None = None
    status: str
    resolved_name: str | None = None
    note: str | None = None


class PreviewOnuOut(BaseModel):
    """Satu ONU dalam preview dry-run: perintah yang AKAN dijalankan."""

    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    onu_name: str | None = None
    commands: list[str] = Field(default_factory=list)
    before: dict = Field(default_factory=dict)
    after: dict = Field(default_factory=dict)
    skipped: bool = False
    skip_reason: str | None = None


class PreviewOut(BaseModel):
    preset_id: uuid.UUID
    preset_name: str
    olt_id: uuid.UUID
    olt_name: str
    onus: list[PreviewOnuOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ApplyOnuOut(BaseModel):
    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    onu_name: str | None = None
    result: str
    commands: list[str] = Field(default_factory=list)
    error: str | None = None


class ApplyOut(BaseModel):
    preset_id: uuid.UUID
    preset_name: str
    olt_id: uuid.UUID
    olt_name: str
    applied: int = 0
    failed: int = 0
    skipped: int = 0
    results: list[ApplyOnuOut] = Field(default_factory=list)


class RebootOut(BaseModel):
    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    onu_name: str | None = None
    result: str
    error: str | None = None
    # A1: catatan jujur — "applied" = perintah reboot terkirim (bukan
    # konfirmasi ONU benar-benar reboot; verifikasi di polling berikutnya).
    note: str | None = None


class RenameIn(BaseModel):
    """Rename ONU manual (A2) — nama diketik NOC, bukan dari PPPoE."""

    name: str = Field(min_length=1, max_length=100, description="Nama baru (divalidasi service: UPPERCASE, maks 26 karakter)")
    description: str | None = Field(default=None, max_length=200, description="Deskripsi (opsional; kosong = pakai nama baru; maks 64 karakter)")


class RenameOut(BaseModel):
    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    onu_name: str | None = None
    onu_name_old: str | None = None
    onu_name_new: str | None = None
    result: str
    error: str | None = None


class DeleteIn(BaseModel):
    """Hapus ONU (A4) — konfirmasi 1 lapis di UI; confirm_name opsional.

    Revisi 2 Des 20:54 (user): konfirmasi delete TIDAK perlu ketik nama.
    Bila confirm_name diberikan (tidak kosong), server tetap memverifikasi
    cocok dengan nama ONU di DB (case-insensitive) — tidak cocok -> 422.
    Bila tidak diberikan / kosong, validasi dilewati.
    """

    confirm_name: str | None = Field(default=None, max_length=100, description="Opsional: nama ONU untuk verifikasi tambahan (bila diisi, harus cocok dengan nama di DB)")


class DeleteOut(BaseModel):
    onu_id: uuid.UUID
    pon_label: str
    onu_index: int
    onu_name: str | None = None
    result: str
    error: str | None = None
    # A4: True kalau ONU terdaftar ulang otomatis sesudah deregister
    # (masih tercolok) — hapus permanen butuh cabut fisik dulu.
    reregistered: bool | None = None
    note: str | None = None


class ProvisioningAuditOut(ORMModel):
    id: uuid.UUID
    preset_id: uuid.UUID | None = None
    preset_name: str | None = None
    olt_id: uuid.UUID | None = None
    olt_name: str | None = None
    onu_id: uuid.UUID | None = None
    pon_label: str | None = None
    onu_index: int | None = None
    onu_name: str | None = None
    action: str
    detail: dict | None = None
    result: str
    error: str | None = None
    performed_by: str | None = None
    created_at: datetime


# --- Pruning ONU otomatis (disisipkan sebelum __all__ di app/schemas/__init__.py) ---

class PruningRunIn(BaseModel):
    """Body POST /api/pruning/run. Default dry-run (aman).

    Batas validasi (bug #5, 3 Des 2026): threshold di bawah 0,5 jam
    membuat proteksi last_seen tidak bermakna (satu snapshot rusak bisa
    menghapus ONU yang baru hilang sesaat); max_per_olt di atas 100
    mengalahkan cap batch. Batas ini HANYA di lapisan API — loop
    terjadwal internal memakai nilai config, bukan schema ini.
    """

    dry_run: bool = True
    olt_ids: list[uuid.UUID] | None = None
    max_per_olt: int | None = Field(default=None, ge=1, le=100)
    threshold_hours: float | None = Field(default=None, ge=0.5, le=168)


class PruningCandidateOut(BaseModel):
    onu_uuid: uuid.UUID
    pon: str
    onu_number: int
    name: str | None = None
    status: str
    last_seen: datetime | None = None
    reason: str


class PruningPonCandidateOut(BaseModel):
    """Detail satu PON hantu (bug #2) dalam hasil dry-run/apply."""

    pon_id: uuid.UUID
    pon: str
    slot: int
    port: int
    total_onu: int = 0
    last_poll: datetime | None = None
    reason: str


class PruningOltResultOut(BaseModel):
    olt_id: uuid.UUID
    olt_name: str
    status: str
    candidates: int = 0
    candidate_detail: list[PruningCandidateOut] = []
    deleted: int = 0
    # PON hantu (bug #2) — dihapus dalam siklus yang sama.
    pon_candidates: int = 0
    pon_candidate_detail: list[PruningPonCandidateOut] = []
    pon_deleted: int = 0
    skipped_reason: str | None = None
    error: str | None = None
    live_onu_count: int | None = None
    db_onu_count: int | None = None
    duration_seconds: float = 0.0


class PruningRunOut(BaseModel):
    run_id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None = None
    dry_run: bool
    mode: str
    total_olts_checked: int = 0
    total_olts_skipped: int = 0
    total_candidates: int = 0
    total_deleted: int = 0
    # PON hantu (bug #2).
    total_pon_candidates: int = 0
    total_pon_deleted: int = 0
    error: str | None = None
    per_olt: list[PruningOltResultOut] = []


class PruningRunListOut(ORMModel):
    id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None = None
    dry_run: bool
    mode: str
    status: str
    total_olts_checked: int = 0
    total_candidates: int = 0
    total_deleted: int = 0
    total_skipped: int = 0
    error: str | None = None


class PruningAuditOut(ORMModel):
    id: uuid.UUID
    run_id: uuid.UUID
    olt_id: uuid.UUID | None = None
    olt_name: str | None = None
    pon_label: str | None = None
    onu_number: int | None = None
    onu_name: str | None = None
    onu_status: str | None = None
    last_seen: datetime | None = None
    deleted_at: datetime
    backup_table: str | None = None

# --------------------------------------------------------------------------
# Rekonsiliasi nama ONU dari web perangkat
# --------------------------------------------------------------------------


class NameReconRunIn(BaseModel):
    """Body POST /api/name-reconciliation/run. Default dry-run (aman).

    max_per_olt di atas 100 mengalahkan cap batch — batas ini HANYA di
    lapisan API; loop terjadwal internal memakai nilai config, bukan
    schema ini. max_per_olt default dari config (100).
    """

    dry_run: bool = True
    olt_ids: list[uuid.UUID] | None = None
    max_per_olt: int | None = Field(default=None, ge=1, le=200)


class NameReconCandidateOut(BaseModel):
    onu_uuid: uuid.UUID
    pon: str
    onu_number: int
    old_name: str | None = None
    new_name: str
    status: str
    reason: str


class NameReconOltResultOut(BaseModel):
    olt_id: uuid.UUID
    olt_name: str
    status: str
    candidates: int = 0
    candidate_detail: list[NameReconCandidateOut] = []
    updated: int = 0
    skipped_reason: str | None = None
    error: str | None = None
    web_onu_count: int | None = None
    db_onu_count: int | None = None
    web_agree: int | None = None
    web_compared: int | None = None
    fetch_errors: int = 0
    duration_seconds: float = 0.0


class NameReconRunOut(BaseModel):
    run_id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None = None
    dry_run: bool
    mode: str
    total_olts_checked: int = 0
    total_olts_skipped: int = 0
    total_candidates: int = 0
    total_updated: int = 0
    error: str | None = None
    per_olt: list[NameReconOltResultOut] = []


class NameReconRunListOut(ORMModel):
    id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None = None
    dry_run: bool
    mode: str
    status: str
    total_olts_checked: int = 0
    total_candidates: int = 0
    total_updated: int = 0
    total_skipped: int = 0
    error: str | None = None


class NameReconAuditOut(ORMModel):
    id: uuid.UUID
    run_id: uuid.UUID
    olt_id: uuid.UUID | None = None
    olt_name: str | None = None
    pon_label: str | None = None
    onu_number: int | None = None
    old_name: str | None = None
    new_name: str | None = None
    onu_status: str | None = None
    updated_at: datetime
    backup_table: str | None = None

__all__ = [
    "LoginRequest",
    "UserOut",
    "UserCreate",
    "UserListOut",
    "TokenResponse",
    "KPIOut",
    "OpticalSummaryOut",
    "RxDistributionOut",
    "WorstONUOut",
    "SlaPeriodOut",
    "SlaFleetOut",
    "SlaByAreaOut",
    "SlaByOltOut",
    "SlaByPonOut",
    "SlaWorstOnuOut",
    "SlaByReasonOut",
    "SlaResponse",
    "TrafficHistoryPointOut",
    "OLTGroupSummaryOut",
    "OLTSummaryOut",
    "OLTDetailOut",
    "OLTCreate",
    "OLTUpdate",
    "UplinkPortOut",
    "PONDetailOut",
    "ONUDetailOut",
    "ONUHistoryOut",
    "AlarmOut",
    "ActionResult",
    "ThresholdOut",
    "ThresholdUpdate",
    "PollingIntervalOut",
    "PollingIntervalUpdate",
    "TelegramConfigOut",
    "TelegramConfigUpdate",
    "WSEvent",
    "WS_OLT_STATUS",
    "WS_ONU_STATUS",
    "WS_OPTICAL",
    "WS_ALARM",
    "WS_KPI",
    "WS_POLL_CYCLE",
    "PresetConditions",
    "PresetTemplate",
    "PresetCreate",
    "PresetUpdate",
    "PresetOut",
    "MatchedOnuOut",
    "PreviewOnuOut",
    "PreviewOut",
    "ApplyOnuOut",
    "ApplyOut",
    "RebootOut",
    "RenameIn",
    "RenameOut",
    "DeleteIn",
    "DeleteOut",
    "ProvisioningAuditOut",
    "PruningRunIn",
    "PruningCandidateOut",
    "PruningPonCandidateOut",
    "PruningOltResultOut",
    "PruningRunOut",
    "PruningRunListOut",
    "PruningAuditOut",
    "NameReconRunIn",
    "NameReconCandidateOut",
    "NameReconOltResultOut",
    "NameReconRunOut",
    "NameReconRunListOut",
    "NameReconAuditOut",
]
