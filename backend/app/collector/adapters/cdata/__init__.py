"""Adapter C-Data (FD1604S dkk.) — OLT GPON yang manajemennya lewat web API
`cgi-bin/h.cgi`, SSH-nya tidak memberi shell.

Dipakai kalau `olt.web_enabled` (lihat `CDataWebCollector`). Urutan poll
ditentukan scheduler: SSH -> Telnet -> Web -> SNMP.
"""

from __future__ import annotations

from app.collector.base import Collector
from app.models import OLT

from app.collector.adapters.cdata.web import CDataWebCollector


def build_collectors(olt: OLT) -> list[Collector]:
    """Collector aktif untuk satu OLT C-Data (web saja)."""
    collectors: list[Collector] = []
    if olt.web_enabled:
        collectors.append(CDataWebCollector(olt))
    return collectors


__all__ = ["CDataWebCollector", "build_collectors"]
