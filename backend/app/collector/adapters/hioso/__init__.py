"""Adapter HIOSO (HA7304 dkk.) — OLT EPON yang manajemennya lewat web ASP
(`onuAllPonOnuList.asp` + `system.asp`), login HTTP Basic Auth.

Dipakai kalau `olt.vendor` HIOSO dan `olt.web_enabled` (lihat
`HiosoWebCollector`). Urutan poll ditentukan scheduler: SSH -> Telnet ->
Web -> SNMP (HIOSO hanya Web; SNMP-nya mati di perangkat).
"""

from __future__ import annotations

from app.collector.base import Collector
from app.models import OLT

from app.collector.adapters.hioso.web import HiosoWebCollector


def build_collectors(olt: OLT) -> list[Collector]:
    """Collector aktif untuk satu OLT HIOSO (web saja)."""
    collectors: list[Collector] = []
    if olt.web_enabled and (olt.vendor or "").upper().startswith("HIOSO"):
        collectors.append(HiosoWebCollector(olt))
    return collectors


__all__ = ["HiosoWebCollector", "build_collectors"]
