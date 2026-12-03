"""Unit test sinyal stale API daftar ONU (bug #3, 4 Des 2026).

`is_onu_stale` di app.api.olts — fungsi murni, dipakai `list_pon_onus`
untuk mengisi `ONUDetailOut.is_stale` / `last_seen_live`.

Definisi stale SAMA dengan kriteria deleter `find_candidates` di
app.services.onu_pruning: penanda utama `last_seen_live`, fallback ke
`created_at` bila NULL, ambang 1 jam (LAST_SEEN_THRESHOLD_HOURS).
Bedanya dengan deleter: bila KEDUANYA NULL (tidak ada penanda waktu sama
sekali), deleter MELEWATI baris itu (fail-closed, jangan hapus yang tidak
bisa dinilai), sementara fungsi ini mengembalikan True (fail-visible —
tampilkan sebagai stale supaya operator melihatnya).

KODE LAMA: `is_onu_stale` TIDAK ADA — API tidak mengembalikan sinyal stale
sama sekali (`ONUDetailOut` tanpa `last_seen_live`/`is_stale`). Test di
bawah gagal di kode lama (ImportError / AttributeError).

Murni — tidak ada akses jaringan/device/DB.

Jalankan dari /opt/jogomon/backend:
    .venv/bin/python tests/test_onu_stale_api.py
atau:
    .venv/bin/python -m unittest tests.test_onu_stale_api
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.api.olts import is_onu_stale  # noqa: E402
from app.models import ONU  # noqa: E402

UTC = timezone.utc


def _now() -> datetime:
    return datetime.now(UTC)


def _onu(**kw) -> ONU:
    o = ONU()
    o.last_seen_live = kw.get("last_seen_live", _now() - timedelta(minutes=5))
    o.created_at = kw.get("created_at", _now() - timedelta(days=30))
    return o


class TestIsOnuStale(unittest.TestCase):
    """Sinyal stale per ONU — konsisten dengan ambang deleter (1 jam)."""

    def test_fresh_tidak_stale(self):
        # Terlihat di snapshot live 5 menit lalu.
        self.assertFalse(is_onu_stale(_onu(), _now()))

    def test_last_seen_live_2_jam_lalu_stale(self):
        o = _onu(last_seen_live=_now() - timedelta(hours=2))
        self.assertTrue(is_onu_stale(o, _now()))

    def test_batas_ambang_1_jam(self):
        # Tepat 59 menit -> belum stale; tepat 61 menit -> stale.
        self.assertFalse(
            is_onu_stale(
                _onu(last_seen_live=_now() - timedelta(minutes=59)), _now()
            )
        )
        self.assertTrue(
            is_onu_stale(
                _onu(last_seen_live=_now() - timedelta(minutes=61)), _now()
            )
        )

    def test_null_last_seen_live_fallback_created_at_lama_stale(self):
        # Baris lama sebelum migrasi yang lolos backfill: last_seen_live
        # NULL, dibuat 30 hari lalu -> stale.
        o = _onu(last_seen_live=None, created_at=_now() - timedelta(days=30))
        self.assertTrue(is_onu_stale(o, _now()))

    def test_null_last_seen_live_tapi_baru_dibuat_tidak_stale(self):
        # Baris baru (created_at 5 menit lalu) yang belum sempat ditandai
        # poller -> BUKAN stale (jangan tandai baris baru sebagai hantu).
        o = _onu(last_seen_live=None, created_at=_now() - timedelta(minutes=5))
        self.assertFalse(is_onu_stale(o, _now()))

    def test_kedua_null_stale_fail_visible(self):
        # Tidak ada penanda waktu sama sekali -> tampilkan stale (bukan
        # disembunyikan). Deleter tetap MELEWATI baris seperti ini.
        o = _onu(last_seen_live=None, created_at=None)
        self.assertTrue(is_onu_stale(o, _now()))

    def test_ambang_bisa_diubah(self):
        # Threshold parameter tetap dihormati (bukan hardcode 1 jam).
        o = _onu(last_seen_live=_now() - timedelta(hours=2))
        self.assertFalse(is_onu_stale(o, _now(), threshold_hours=3.0))
        self.assertTrue(is_onu_stale(o, _now(), threshold_hours=1.0))

    def test_last_seen_online_tidak_mempengaruhi(self):
        # `last_seen` (terakhir ONLINE) TIDAK dipakai — yang menentukan
        # hanya `last_seen_live` (terakhir muncul di snapshot live, status
        # apa pun). ONU offline yang masih muncul di snapshot = fresh.
        o = _onu(last_seen_live=_now() - timedelta(minutes=5))
        o.last_seen = _now() - timedelta(days=7)  # offline 7 hari
        self.assertFalse(is_onu_stale(o, _now()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
