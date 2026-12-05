"""Config aplikasi — semua nilai sensitif dibaca dari .env, tidak ada hardcode."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# .env dicari di root repo (~/JOGOMON/.env) lalu fallback ke backend/.env
_BACKEND_DIR = Path(__file__).resolve().parent.parent
_ENV_FILES = (_BACKEND_DIR.parent / ".env", _BACKEND_DIR / ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App ---
    app_name: str = "JOGO-MON"
    api_prefix: str = "/api"
    log_level: str = "INFO"

    # --- Branding (white-label) ---
    # Nama/logo yang tampil di UI (via GET /api/branding). Default = merek
    # saat ini (JOGO-MON / Joglonet) supaya instalasi produksi tidak
    # berubah. Instalasi komersial baru mengeset env BRAND_* (lihat
    # docs/white-label.md). Tagline/logo kosong = tidak ada tagline/logo
    # kustom (UI memakai teks generik dari i18n dan /logo.png bawaan).
    brand_app_name: str = "JOGO-MON"
    brand_company_name: str = "Joglonet"
    brand_tagline: str = ""
    brand_logo_url: str = ""

    # --- Database ---
    database_url: str = "postgresql+asyncpg://fams:fams@localhost:5432/olt_monitoring"
    db_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # --- Cache ---
    redis_url: str = "redis://localhost:6379/1"

    # --- Auth ---
    secret_key: str = "dev-only-insecure-key-change-me"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 720
    # Cookie sesi (jm_token) hanya dikirim lewat HTTPS kalau True.
    # Default True = perilaku lama (produksi HTTPS aman). Instalasi
    # Docker default HTTP harus mengeset COOKIE_SECURE=false di .env
    # (lihat .env.example) — kalau True di HTTP, browser menolak
    # menyimpan cookie dan login gagal diam-diam (401 di semua API).
    cookie_secure: bool = True

    @field_validator("secret_key")
    @classmethod
    def _reject_default_secret(cls, v: str) -> str:
        # JM-08: jangan pernah jalan dengan secret default (nilai publik).
        # Fail-to-start kalau SECRET_KEY belum diset / masih default.
        if not v or v == "dev-only-insecure-key-change-me":
            raise ValueError(
                "SECRET_KEY belum diset (masih default). Set SECRET_KEY "
                "di environment/.env sebelum menjalankan backend."
            )
        return v

    # --- Enkripsi kredensial device (Fernet). Kosong = simpan plain-text (dev only). ---
    credential_key: str | None = None

    # --- Seed admin ---
    seed_admin_username: str = "admin"
    seed_admin_password: str | None = None

    # --- CORS ---
    # NoDecode: nilai dari .env berupa "a,b,c", bukan JSON — biar validator
    # `_split_origins` yang memecah, bukan json.loads pydantic-settings.
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3100"]

    # --- Collector ---
    polling_enabled: bool = True
    polling_concurrency: int = 4
    ssh_timeout: int = 15
    snmp_timeout: int = 5
    snmp_retries: int = 1

    # --- Pruning ONU otomatis (baris stale) ---
    # Ambang last_seen: baris yang tidak ada di snapshot live DAN
    # last_seen-nya lebih tua dari ini yang dihapus. Default 1 jam
    # (disetujui user 3 Des 2026 — ~25 poll, aman dari snapshot rusak).
    onu_prune_last_seen_hours: float = 1.0
    # OLT hanya di-prune kalau last_poll-nya lebih fresh dari ini.
    onu_prune_snapshot_fresh_hours: float = 1.0
    # Maks baris yang dihapus per OLT per run (apply).
    onu_prune_max_per_olt: int = 20
    # Interval loop terjadwal (jam). Default 1 jam (sekali jalan, 4 Des
    # 2026 — deleter kini murah karena tidak fetch live; dulu 6 jam karena
    # tiap siklus fetch ulang 26 OLT ~4,5 menit). Env ONU_PRUNE_INTERVAL_HOURS.
    onu_prune_interval_hours: float = 1.0
    # False = loop terjadwal hanya dry-run. True = loop terjadwal
    # boleh DELETE. Default False — apply pertama menunggu 'gas' user.
    onu_prune_auto_apply: bool = False
    # --- Rekonsiliasi nama ONU dari web perangkat ---
    # Nama lengkap dibaca per-ONU dari web (/onumgmt?form=base-info) lalu
    # ditulis ke DB bila nama DB adalah prefix dari nama web dan nama web
    # lebih panjang. Hanya tulis ke DB — tidak ada write ke perangkat.
    # Sraten + Ngawen dikecualikan selamanya.
    # OLT hanya direkonsiliasi kalau last_poll-nya lebih fresh dari ini.
    onu_name_recon_snapshot_fresh_hours: float = 1.0
    # Maks baris yang di-update per OLT per run (apply).
    onu_name_recon_max_per_olt: int = 100
    # Interval loop terjadwal (jam). Default 6 jam — nama berubah lambat;
    # satu siklus fleet ~2,5 menit (fetch web per ONU 0,05 dtk).
    # Env ONU_NAME_RECON_INTERVAL_HOURS.
    onu_name_recon_interval_hours: float = 6.0
    # False = loop terjadwal hanya dry-run. True = loop terjadwal boleh
    # UPDATE. Default False — apply pertama menunggu 'gas' user.
    onu_name_recon_auto_apply: bool = False


    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        """Terima "a,b,c" dari .env maupun list dari kode."""
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @property
    def is_credential_encryption_enabled(self) -> bool:
        return bool(self.credential_key)


@lru_cache
def get_settings() -> Settings:
    """Cached supaya .env dibaca sekali per proses."""
    return Settings()


settings = get_settings()
