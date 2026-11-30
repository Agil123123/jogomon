"""Branding white-label: nama/logo perusahaan dari konfigurasi.

Endpoint PUBLIK (tanpa auth) supaya halaman login + wallboard bisa
menampilkan merek sebelum login. Nilai berasal dari env BRAND_* di
`app.config.Settings` (default = JOGO-MON / Joglonet). Lihat
docs/white-label.md untuk cara mengeset merek pada instalasi baru.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings

router = APIRouter(prefix="/branding", tags=["branding"])


class BrandingOut(BaseModel):
    app_name: str
    company_name: str
    tagline: str
    logo_url: str


@router.get("", response_model=BrandingOut)
async def get_branding() -> BrandingOut:
    """Kembalikan merek aktif (dari env BRAND_*; default JOGO-MON/Joglonet)."""
    return BrandingOut(
        app_name=settings.brand_app_name,
        company_name=settings.brand_company_name,
        tagline=settings.brand_tagline,
        logo_url=settings.brand_logo_url,
    )
