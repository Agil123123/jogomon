// ============================================================
// JOGO-MON — Utility Functions
// ============================================================

import { getTranslations } from '@/lib/i18n';

/**
 * Classify Rx power (dBm) into severity levels
 * Based on PRD threshold defaults
 */
export function classifyRxPower(
  rx: number | null,
  thresholds = { normal_min: -25, warning_min: -27, critical_min: -30 }
): 'normal' | 'warning' | 'critical' | 'very_critical' | 'unknown' {
  if (rx === null || rx === undefined) return 'unknown';
  if (rx >= thresholds.normal_min) return 'normal';
  if (rx >= thresholds.warning_min) return 'warning';
  if (rx >= thresholds.critical_min) return 'critical';
  return 'very_critical';
}

/**
 * Get CSS color for Rx classification
 */
export function getRxColor(classification: string): string {
  switch (classification) {
    case 'normal': return '#4EDEA3';
    case 'warning': return '#F59E0B';
    case 'critical': return '#F43F5E';
    case 'very_critical': return '#dc2626';
    default: return '#64748B';
  }
}

/**
 * Format dBm value with sign
 */
export function formatDbm(value: number | null): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(2)} dBm`;
}

/**
 * Format network traffic (Mbps / Gbps)
 */
export function formatTraffic(mbps: number | null | undefined): string {
  if (mbps === null || mbps === undefined) return '—';
  if (mbps === 0) return '0 Mbps';
  if (mbps < 1) return `${(mbps * 1024).toFixed(0)} Kbps`;
  if (mbps >= 1000) return `${(mbps / 1000).toFixed(2)} Gbps`;
  return `${mbps.toFixed(1)} Mbps`;
}

/**
 * Relative time formatting — mengikuti bahasa aktif (id/en)
 */
export function timeAgo(dateStr: string | null): string {
  const t = getTranslations();
  if (!dateStr) return t.timeNever;

  const now = new Date();
  const date = new Date(dateStr);
  const diff = Math.floor((now.getTime() - date.getTime()) / 1000);

  if (diff < 5) return t.timeJustNow;
  if (diff < 60) return `${diff} ${t.timeUnitSec} ${t.timeAgoSuffix}`;
  if (diff < 3600) return `${Math.floor(diff / 60)} ${t.timeUnitMin} ${t.timeAgoSuffix}`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} ${t.timeUnitHour} ${t.timeAgoSuffix}`;
  return `${Math.floor(diff / 86400)} ${t.timeUnitDay} ${t.timeAgoSuffix}`;
}

/**
 * Format uptime from seconds
 */
export function formatUptime(seconds: number | null): string {
  if (!seconds) return '—';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

/**
 * Format percentage
 */
export function formatPercent(value: number | null): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(1)}%`;
}

/**
 * Format temperature
 */
export function formatTemp(value: number | null): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(0)}°C`;
}

/**
 * Merge classnames (simple cn utility)
 */
export function cn(...classes: (string | boolean | undefined | null)[]): string {
  return classes.filter(Boolean).join(' ');
}

/**
 * Get beacon class based on status
 */
export function getBeaconClass(status: string): string {
  switch (status) {
    case 'online': return 'beacon beacon-online';
    case 'warning': case 'degraded': return 'beacon beacon-warning';
    case 'critical': case 'offline': return 'beacon beacon-critical';
    default: return 'beacon beacon-offline';
  }
}

/**
 * Get badge class based on status/severity
 */
export function getBadgeClass(value: string): string {
  switch (value) {
    case 'online': case 'normal': case 'active': return 'badge-online';
    case 'warning': case 'acknowledged': return 'badge-warning';
    case 'critical': case 'very_critical': return 'badge-critical';
    case 'offline': case 'closed': return 'badge-offline';
    case 'info': return 'badge-info';
    default: return 'badge-offline';
  }
}

/**
 * Format tanggal konsisten DD/MM/YYYY (locale id-ID) — polish #12.
 * Dipakai seluruh aplikasi; jangan pakai toLocaleDateString() tanpa locale
 * (default en-US -> M/D/Y ambigu, "4/12/2026" bisa dibaca 12 April).
 * Mengembalikan "—" untuk tanggal kosong/tidak valid.
 */
export function formatDateId(dateStr: string | Date | null | undefined): string {
  if (!dateStr) return '—';
  const d = dateStr instanceof Date ? dateStr : new Date(dateStr);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString('id-ID', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  });
}

/**
 * Format tanggal + jam konsisten DD/MM/YYYY HH:mm (locale id-ID) — polish #12.
 * Contoh: "04/12/2026 10:24".
 */
export function formatDateTimeId(dateStr: string | Date | null | undefined): string {
  if (!dateStr) return '—';
  const d = dateStr instanceof Date ? dateStr : new Date(dateStr);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('id-ID', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

/**
 * Decode entitas HTML di nama pelanggan — polish #14.
 * Perangkat HSGQ/HIOSO menyimpan apostrof sebagai "&#039;" (dan varian
 * lain), mis. "FINA NI&#039;MAH". Decode di lapisan tampil; JANGAN tulis
 * balik ke DB (poll berikutnya menimpa dari CLI perangkat).
 * Menangani juga entitas yang terpotong di akhir: "&#039" tanpa ";" (kode
 * lengkap, hanya ";" yang hilang karena cap tampilan CLI 12 karakter)
 * di-decode jadi "'"; "&#03" (kode ikut terpotong, tidak bisa di-decode
 * pasti) dibuang — nama lengkapnya harus dipulihkan dari PPPoE.
 */
export function decodeHtmlEntities(raw: string | null | undefined): string {
  if (!raw) return '';
  const entityMap: Record<string, string> = {
    '&#039;': "'",
    '&#39;': "'",
    '&apos;': "'",
    '&quot;': '"',
    '&#34;': '"',
    '&amp;': '&',
    '&#38;': '&',
    '&lt;': '<',
    '&#60;': '<',
    '&gt;': '>',
    '&#62;': '>',
    '&nbsp;': ' ',
  };
  let out = raw;
  // Entitas lengkap dulu (&#039; dll).
  out = out.replace(/&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);/g, (m) => {
    if (entityMap[m]) return entityMap[m];
    const dec = m.match(/^&#(\d+);$/);
    if (dec) return String.fromCharCode(Number(dec[1]));
    const hex = m.match(/^&#x([0-9a-fA-F]+);$/);
    if (hex) return String.fromCharCode(parseInt(hex[1], 16));
    return m;
  });
  // Entitas numerik 3-digit terpotong di akhir ("FINA NI&#039" — kodenya
  // lengkap, hanya ";" yang hilang karena cap tampilan CLI 12 karakter):
  // decode jadi karakternya ("FINA NI'"), jangan dibuang — polish #14 (sisa).
  const trunc = out.match(/&#(\d{3})$/);
  if (trunc) {
    const code = Number(trunc[1]);
    if (code >= 32 && code <= 126) {
      out = out.slice(0, -trunc[0].length) + String.fromCharCode(code);
    }
  }
  // Entitas yang lebih pendek ("FARIH NU&#03" — kodenya ikut terpotong,
  // tidak bisa di-decode dengan pasti): buang sisa "&..." yang tidak
  // lengkap — itu potongan entitas, bukan nama.
  out = out.replace(/&(#\d*|#x[0-9a-fA-F]*|[a-zA-Z]*)$/, '');
  return out;
}

/**
 * Petakan pesan error mentah auto-naming ke Bahasa Indonesia yang dimengerti
 * NOC — polish #13. Pesan mentah tetap disimpan di tooltip/detail.
 * "code 1" (HSGQ), "code 21" (HIOSO), "code 2" (VSOL) adalah kode SUKSES
 * penyimpanan, bukan error — jangan tampilkan sebagai error.
 */
export function friendlyNamingError(raw: string | null | undefined): string {
  if (!raw) return '—';
  const s = raw.toLowerCase();
  if (s.includes('onutable array not found'))
    return 'Gagal verifikasi: daftar ONU tidak ditemukan di halaman OLT';
  if (s.includes('list fetch failed') || s.includes('onuall fetch failed'))
    return 'Gagal verifikasi: daftar ONU dari OLT tidak bisa diambil';
  if (s.includes('failed-verify'))
    return 'Gagal verifikasi: nama baru tidak terkonfirmasi di perangkat';
  if (s.includes('rename failed') || s.includes('save failed'))
    return 'Gagal menyimpan nama ke perangkat';
  if (s.includes('http none') || s.includes('connection') || s.includes('timeout'))
    return 'Gagal terhubung ke OLT saat verifikasi';
  if (s.includes('rekonstruksi dari dry-run'))
    return 'Data hasil rekonstruksi dari dry-run (bukan rename live)';
  return raw;
}

/**
 * Label ramah untuk kode save perangkat — polish #13.
 * 1 = HSGQ, 21 = HIOSO, 2 = VSOL: semuanya SUKSES (bukan error).
 */
export function friendlySaveCode(code: number | null | undefined, vendor?: string | null): string {
  if (code === null || code === undefined) return '—';
  if (code === 1) return 'Tersimpan (kode 1 — HSGQ)';
  if (code === 21) return 'Tersimpan (kode 21 — HIOSO)';
  if (code === 2) return 'Tersimpan (kode 2 — VSOL)';
  if (code === 0) return 'Tersimpan (kode 0)';
  return `Kode ${code}${vendor ? ` — ${vendor}` : ''} (periksa manual)`;
}

/**
 * Label manusiawi untuk alasan disconnect ONU (dari `show alarm-history`).
 * Dying Gasp = ONU sempat kirim sinyal mati (listrik pelanggan padam);
 * Laser Out = sinyal hilang tanpa dying gasp (kabel putus / redaman).
 */
export function disconnectReasonLabel(reason: string | null | undefined): string | null {
  if (!reason) return null;
  const labels: Record<string, string> = {
    dying_gasp: 'Dying Gasp',
    laser_out: 'Laser Out',
    manual_reboot: 'Manual Reboot',
  };
  return labels[reason] ?? reason.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}
