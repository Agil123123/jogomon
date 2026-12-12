// ============================================================
// JOGO-MON — API Client
// Centralized API calls; currently uses mock data.
// Toggle USE_MOCK to false when backend is ready.
// ============================================================
import {
  getMockOLTDetail, getMockONUs, getMockONUHistory,
  mockThreshold, mockPollingInterval, getMockTrafficHistory, mockTelegramConfig,
  getMockKPI, getMockOpticalSummary, getMockRxDistribution, getMockWorstONUs,
  getMockOLTs, getMockAlarms, getOLTGroups, getMockGroupSummaries, OLT_GROUP_ALL,
  type KPI, type OpticalSummary, type RxDistribution, type WorstONU,
  type OLTSummary, type OLTDetail, type Alarm, type AlarmSummary, type ONUDetail, type ONUHistory,
  type Threshold, type PollingInterval, type TrafficHistoryPoint, type TelegramConfig,
  type OLTGroupSummary,
} from './mock-data';
import { useAuthStore } from './store';

const USE_MOCK = false;
const API_BASE_RAW = (process.env.NEXT_PUBLIC_API_URL || '').trim().replace(/\/$/, '');
function getApiBase(): string {
  if (API_BASE_RAW) return API_BASE_RAW;
  if (typeof window !== 'undefined') {
    const { hostname, host, protocol, port } = window.location;
    if (hostname !== 'localhost' && hostname !== '127.0.0.1' && hostname !== '') {
      // dev via :3100 tanpa nginx (contoh 157.15.73.34:3100) -> langsung ke :8100
      if (port === '3100') return `${protocol}//${hostname}:8100/api`;
      // prod via nginx (jogomon.joglonet.my.id / IP :80/:443) -> same-origin /api
      return `${protocol}//${host}/api`;
    }
  }
  return 'http://localhost:8100/api';
}

/** Semua endpoint dashboard menerima scope grup site opsional. Sentinel
 *  "semua grup" tidak dikirim ke backend — absennya param artinya fleet-wide. */
function scopeQuery(group?: string, extra?: Record<string, string>): string {
  const params = new URLSearchParams(extra);
  if (group && group !== OLT_GROUP_ALL) params.set('group', group);
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

// --- Fetch wrapper ---
// 401 = sesi habis / token invalid -> auto logout + redirect ke /login
// biar tidak silent "Failed to create OLT: Kredensial tidak valid..."
let _401Redirecting = false;
async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  // JM-06/07: token di httpOnly cookie — browser mengirimnya otomatis
  // (same-origin). JavaScript tidak lagi membaca/mengirim token.
  const res = await fetch(`${getApiBase()}${path}`, {
    ...options,
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      ...options?.headers,
    },
  });
  if (!res.ok) {
    // 401 khusus: sesi habis / token invalid -> auto logout + redirect. Guard biar tidak spam redirect dari banyak request paralel.
    if (res.status === 401 && !path.includes('/auth/login')) {
      const body = await res.json().catch(() => ({ detail: 'Kredensial tidak valid atau token kedaluwarsa' }));
      const rawDetail =
        typeof (body as { detail?: unknown })?.detail === 'string'
          ? (body as { detail: string }).detail
          : 'Kredensial tidak valid atau token kedaluwarsa';
      if (!_401Redirecting) {
        _401Redirecting = true;
        try { useAuthStore.getState().logout(); } catch {}
        if (typeof window !== 'undefined' && !window.location.pathname.startsWith('/login')) {
          setTimeout(() => { window.location.href = '/login'; _401Redirecting = false; }, 600);
        } else { _401Redirecting = false; }
      }
      throw new Error(`Sesi habis — silakan login ulang. (${rawDetail})`);
    }
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    let msg: string;
    if (Array.isArray((err as unknown as { detail: unknown })?.detail)) {
      const arr = (err as { detail: unknown[] }).detail;
      msg = arr.map((d: unknown) => {
        if (typeof d === 'string') return d;
        if (d && typeof d === 'object' && 'msg' in d) return String((d as { msg: unknown }).msg);
        try { return JSON.stringify(d); } catch { return String(d); }
      }).join(' | ');
    } else if (typeof (err as { detail?: unknown })?.detail === 'string') {
      msg = (err as { detail: string }).detail;
    } else if ((err as { detail?: unknown })?.detail) {
      try { msg = JSON.stringify((err as { detail: unknown }).detail); } catch { msg = String((err as { detail: unknown }).detail); }
    } else {
      msg = res.statusText || `HTTP ${res.status}`;
    }
    throw new Error(msg);
  }
  return res.json();
}

// --- Auth ---
// JM-06/07: login mengembalikan user saja. Token TIDAK ada di body —
// backend menyetelnya sebagai httpOnly cookie (Set-Cookie).
export async function apiLogin(username: string, password: string): Promise<{ id: string; username: string; role: 'admin' | 'viewer' | 'super_admin' }> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 500));
    return { id: '1', username, role: 'admin' };
  }
  return apiFetch('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  });
}

// Ganti password akun yang sedang login. Sukses -> cookie sesi dihapus
// server; frontend wajib logout lokal + arahkan ke /login.
export async function apiChangePassword(currentPassword: string, newPassword: string): Promise<{ success: boolean; message: string }> {
  return apiFetch('/auth/change-password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
}

// --- User Management (Fase 1) ---
export type AppUser = {
  id: string;
  username: string;
  role: 'admin' | 'viewer' | 'super_admin';
  is_active: boolean;
  created_at: string;
};

export async function apiListUsers(): Promise<AppUser[]> {
  return apiFetch('/users');
}

export async function apiCreateUser(username: string, password: string, role: 'admin' | 'viewer'): Promise<AppUser> {
  return apiFetch('/users', {
    method: 'POST',
    body: JSON.stringify({ username, password, role }),
  });
}

export async function apiDeleteUser(id: string): Promise<{ success: boolean; message: string }> {
  return apiFetch(`/users/${id}`, { method: 'DELETE' });
}

// JM-06/07: logout menghapus cookie sesi di server (JS tidak bisa hapus
// httpOnly cookie sendiri).
export async function apiLogout(): Promise<void> {
  if (USE_MOCK) return;
  try {
    await apiFetch('/auth/logout', { method: 'POST' });
  } catch {
    // abaikan: cookie mungkin sudah habis; tetap lanjut logout lokal
  }
}

export type PollingLog = {
  id: string; olt_id: string; olt_name: string; ip_address: string;
  protocol: 'ssh' | 'snmp'; status: 'success' | 'partial' | 'failed';
  error_msg: string | null; duration: number | null; onu_count: number | null; created_at: string;
};

export async function fetchPollingAudit(filters: { protocol?: string; status?: string; limit?: number } = {}): Promise<PollingLog[]> {
  const params = new URLSearchParams();
  if (filters.protocol) params.set('protocol', filters.protocol);
  if (filters.status) params.set('status', filters.status);
  params.set('limit', String(filters.limit ?? 200));
  return apiFetch(`/audit/polling?${params.toString()}`);
}

// --- Audit Penamaan Otomatis ONU ---
// Satu baris per percobaan rename (nama lama -> nama baru) yang dilakukan
// poller auto-naming, plus backfill pilot + siklus 1 (reconstructed=true).
export type AutoNamingAudit = {
  id: string; cycle_started_at: string; olt_id: string | null; olt_name: string;
  olt_ip: string; pon_label: string; onu_id: string; onu_serial: string | null;
  old_name: string | null; new_name: string; source: 'pppoe' | 'lci' | 'static-ip';
  status: 'renamed' | 'failed' | 'save_failed'; save_ok: boolean | null;
  save_code: number | null; error: string | null; reconstructed: boolean;
  created_at: string;
};

export async function fetchAutoNamingAudit(filters: { olt_id?: string; source?: string; status?: string; limit?: number } = {}): Promise<AutoNamingAudit[]> {
  const params = new URLSearchParams();
  if (filters.olt_id) params.set('olt_id', filters.olt_id);
  if (filters.source) params.set('source', filters.source);
  if (filters.status) params.set('status', filters.status);
  params.set('limit', String(filters.limit ?? 200));
  return apiFetch(`/audit/auto-naming?${params.toString()}`);
}

// --- Watchlist "Sinyal Melemah" ---
// BUKAN prediksi LOS (backtest 2 Des 2026: tren Rx tidak memprediksi LOS).
// Satu baris per ONU yang sinyalnya melemah; proyeksi tembus -27 dBm
// dihitung "jika tren berlanjut".
export type RxPrediction = {
  onu_id: string; onu_name: string | null; olt_name: string; olt_ip: string;
  pon_label: string; current_rx: number | null; slope_db_per_day: number | null;
  projected_cross_date: string | null; days_to_threshold: number | null;
  risk_level: 'high' | 'medium'; data_days: number; computed_at: string;
};

export async function fetchRxPredictions(filters: { risk_level?: string; limit?: number } = {}): Promise<RxPrediction[]> {
  const params = new URLSearchParams();
  if (filters.risk_level) params.set('risk_level', filters.risk_level);
  params.set('limit', String(filters.limit ?? 200));
  return apiFetch(`/predictions?${params.toString()}`);
}

// --- Laporan SLA/QoS ---
// Dihitung dari tabel alarms (LOS + level-PON + OLT mati).
//  Waktu mati = dari saat pelanggan putus sampai pulih; kalau ada dua
//  alarm yang waktunya bersamaan, dihitung sekali saja.
//  Rata-rata perbaikan = dari waktu putus sampai pulih.
//  Sinyal lemah (Rx jelek) BUKAN waktu mati — dilaporkan terpisah.
//  uptime_pct_excl_olt_down = uptime kalau waktu OLT mati tidak dihitung
//  (menunjukkan seberapa andal fiber dan ONU-nya saja).
//  uptime_pct = null bila periode seluruhnya sebelum tanggal reset SLA
//  (2 Des 2026) — tidak ada data, bukan 0% atau 100%.
export type SlaFleet = {
  onu_count: number; downtime_seconds: number; downtime_hours: number;
  uptime_pct: number | null; uptime_pct_excl_olt_down: number | null;
  downtime_hours_excl_olt_down: number | null;
  incidents_los: number; active_los: number;
  incidents_olt_unreachable: number; incidents_high_attenuation: number;
  degraded_hours: number;
  mttr_los_mean_min: number | null; mttr_los_median_min: number | null;
  mttr_los_closed_count: number;
  mttr_olt_down_mean_min: number | null; mttr_olt_down_closed_count: number;
};

export type SlaByArea = {
  area: string; onu_count: number; downtime_seconds: number;
  downtime_hours: number; uptime_pct: number;
  uptime_pct_excl_olt_down: number | null; incidents: number;
};

export type SlaByOlt = {
  olt_id: string; olt_name: string; olt_ip: string; group: string;
  onu_count: number; downtime_seconds: number; downtime_hours: number;
  uptime_pct: number; uptime_pct_excl_olt_down: number | null; incidents: number;
};

export type SlaByPon = {
  pon_id: string; olt_name: string; pon_label: string; onu_count: number;
  downtime_seconds: number; downtime_hours: number; uptime_pct: number;
  incidents: number;
};

export type SlaWorstOnu = {
  onu_id: string; onu_name: string | null; olt_name: string; olt_ip: string;
  pon_label: string; downtime_seconds: number; downtime_hours: number;
  uptime_pct: number; incidents: number; top_reason: string;
  likely_idle: boolean; status: string;
};

export type SlaByReason = {
  reason: string; incidents: number; downtime_seconds: number;
  downtime_hours: number;
};

export type SlaResponse = {
  period: { label: string; start: string; end: string; days: number };
  fleet: SlaFleet;
  by_area: SlaByArea[];
  by_olt: SlaByOlt[];
  by_pon: SlaByPon[];
  worst_onu: SlaWorstOnu[];
  by_reason: SlaByReason[];
  notes: string[];
};

export type SlaParams = {
  period?: '7d' | '30d' | '90d';
  month?: string; // YYYY-MM
  group?: string;
  olt_id?: string;
  limit_worst?: number;
};

export async function fetchSla(params: SlaParams = {}): Promise<SlaResponse> {
  const qs = new URLSearchParams();
  if (params.period) qs.set('period', params.period);
  if (params.month) qs.set('month', params.month);
  if (params.group) qs.set('group', params.group);
  if (params.olt_id) qs.set('olt_id', params.olt_id);
  if (params.limit_worst) qs.set('limit_worst', String(params.limit_worst));
  const q = qs.toString();
  return apiFetch(`/sla/${q ? `?${q}` : ''}`);
}

/** Unduh CSV SLA (Kominfo-friendly: periode, area, OLT, PON, ONU/pelanggan,
 *  jumlah insiden, downtime, uptime %, MTTR, penyebab). Memicu download
 *  browser; mengembalikan nama file. */
export async function downloadSlaCsv(params: SlaParams = {}): Promise<string> {
  const qs = new URLSearchParams();
  if (params.period) qs.set('period', params.period);
  if (params.month) qs.set('month', params.month);
  if (params.group) qs.set('group', params.group);
  if (params.olt_id) qs.set('olt_id', params.olt_id);
  const q = qs.toString();
  const res = await fetch(`${getApiBase()}/sla/export${q ? `?${q}` : ''}`, {
    credentials: 'same-origin',
  });
  if (!res.ok) {
    if (res.status === 401) throw new Error('Sesi habis — silakan login ulang.');
    throw new Error(`Gagal mengunduh CSV (${res.status})`);
  }
  const blob = await res.blob();
  const filename =
    res.headers.get('content-disposition')?.match(/filename="?([^";]+)"?/)?.[1]
    || 'sla.csv';
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  return filename;
}

// --- Trafik per pelanggan (GB) ---
// Dari `onu_traffic_daily`: byte = rate sesaat x selang antar sampel
// polling (~140 detik). download = OLT -> ONU, upload = ONU -> OLT.
// 1 GB = 1.000.000.000 byte. Angka ESTIMASI, bukan billing.
// Data mulai 2 Des 2026, OLT HSGQ saja (counter SNMP per-ONU). VSOL /
// HIOSO / C-Data belum menyediakan counter per-ONU — pelanggan di OLT
// itu tidak muncul di laporan ini (bukan 0 GB).
export type TrafficFleet = {
  download_gb: number; upload_gb: number; total_gb: number;
  customers_with_data: number; total_customers: number;
  avg_gb_per_customer: number;
  coverage_first: string | null; coverage_last: string | null;
  data_since: string;
};

export type TrafficByArea = {
  area: string; download_gb: number; upload_gb: number; total_gb: number;
  customers_with_data: number; total_customers: number;
};

export type TrafficByOlt = {
  olt_id: string; olt_name: string; olt_ip: string; group: string;
  download_gb: number; upload_gb: number; total_gb: number;
  customers_with_data: number; total_customers: number;
};

export type TrafficTopTalker = {
  onu_id: string; onu_index: number; onu_name: string | null; status: string;
  olt_id: string; olt_name: string; olt_ip: string; pon_label: string;
  group: string; download_gb: number; upload_gb: number; total_gb: number;
  rate_in_mbps: number | null; rate_out_mbps: number | null;
};

export type TrafficDailyPoint = {
  day: string; download_gb: number; upload_gb: number; total_gb: number;
};

export type TrafficResponse = {
  period: { label: string; start: string; end: string; days: number };
  fleet: TrafficFleet;
  by_area: TrafficByArea[];
  by_olt: TrafficByOlt[];
  top_talkers: TrafficTopTalker[];
  daily: TrafficDailyPoint[];
  notes: string[];
};

export type TrafficParams = {
  period?: '7d' | '30d' | '90d';
  month?: string; // YYYY-MM
  group?: string;
  olt_id?: string;
  limit_top?: number;
};

export async function fetchTraffic(params: TrafficParams = {}): Promise<TrafficResponse> {
  const qs = new URLSearchParams();
  if (params.period) qs.set('period', params.period);
  if (params.month) qs.set('month', params.month);
  if (params.group) qs.set('group', params.group);
  if (params.olt_id) qs.set('olt_id', params.olt_id);
  if (params.limit_top) qs.set('limit_top', String(params.limit_top));
  const q = qs.toString();
  return apiFetch(`/traffic/${q ? `?${q}` : ''}`);
}

/** Unduh CSV trafik per pelanggan (satu baris per pelanggan: download /
 *  upload / total GB, jumlah sampel, cakupan sampel). */
export async function downloadTrafficCsv(params: TrafficParams = {}): Promise<string> {
  const qs = new URLSearchParams();
  if (params.period) qs.set('period', params.period);
  if (params.month) qs.set('month', params.month);
  if (params.group) qs.set('group', params.group);
  if (params.olt_id) qs.set('olt_id', params.olt_id);
  const q = qs.toString();
  const res = await fetch(`${getApiBase()}/traffic/export${q ? `?${q}` : ''}`, {
    credentials: 'same-origin',
  });
  if (!res.ok) {
    if (res.status === 401) throw new Error('Sesi habis — silakan login ulang.');
    throw new Error(`Gagal mengunduh CSV (${res.status})`);
  }
  const blob = await res.blob();
  const filename =
    res.headers.get('content-disposition')?.match(/filename="?([^";]+)"?/)?.[1]
    || 'trafik-pelanggan.csv';
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  return filename;
}

// --- Dashboard ---
export async function fetchKPI(group?: string): Promise<KPI> {
  if (USE_MOCK) return getMockKPI(group);
  return apiFetch(`/dashboard/kpi${scopeQuery(group)}`);
}

export async function fetchOpticalSummary(group?: string): Promise<OpticalSummary> {
  if (USE_MOCK) return getMockOpticalSummary(group);
  return apiFetch(`/dashboard/optical-summary${scopeQuery(group)}`);
}

export async function fetchRxDistribution(group?: string): Promise<RxDistribution[]> {
  if (USE_MOCK) return getMockRxDistribution(group);
  return apiFetch(`/dashboard/rx-distribution${scopeQuery(group)}`);
}

export async function fetchWorstONUs(limit = 10, group?: string): Promise<WorstONU[]> {
  if (USE_MOCK) return getMockWorstONUs(limit, group);
  return apiFetch(`/dashboard/worst-onu${scopeQuery(group, { limit: String(limit) })}`);
}

export async function fetchOLTList(group?: string): Promise<OLTSummary[]> {
  if (USE_MOCK) return getMockOLTs(group);
  return apiFetch(`/dashboard/olt-list${scopeQuery(group)}`);
}

export async function fetchTrafficHistory(group?: string): Promise<TrafficHistoryPoint[]> {
  if (USE_MOCK) return getMockTrafficHistory(group);
  return apiFetch(`/dashboard/traffic-history${scopeQuery(group)}`);
}

// --- Groups (site clusters) ---
export async function fetchOLTGroups(): Promise<string[]> {
  if (USE_MOCK) return getOLTGroups();
  return apiFetch('/dashboard/groups');
}

export async function fetchGroupSummaries(): Promise<OLTGroupSummary[]> {
  if (USE_MOCK) return getMockGroupSummaries();
  return apiFetch('/dashboard/group-summary');
}

// --- OLTs ---
export async function fetchOLTDetail(oltId: string): Promise<OLTDetail | null> {
  if (USE_MOCK) return getMockOLTDetail(oltId);
  return apiFetch(`/olts/${oltId}`);
}

export async function fetchPONONUs(oltId: string, ponId: string): Promise<ONUDetail[]> {
  if (USE_MOCK) return getMockONUs(ponId);
  return apiFetch(`/olts/${oltId}/pons/${ponId}`);
}

export async function fetchONUHistory(oltId: string, ponId: string, onuId: string): Promise<ONUHistory[]> {
  if (USE_MOCK) return getMockONUHistory(onuId);
  return apiFetch(`/olts/${oltId}/pons/${ponId}/onus/${onuId}/history`);
}

// --- Alarms ---
export async function fetchAlarms(filters?: { status?: string; severity?: string; group?: string; active_only?: boolean; limit?: number }): Promise<Alarm[]> {
  if (USE_MOCK) {
    let alarms = [...getMockAlarms(filters?.group)];
    if (filters?.status && filters.status !== 'all') {
      alarms = alarms.filter(a => a.status === filters.status);
    }
    if (filters?.severity && filters.severity !== 'all') {
      alarms = alarms.filter(a => a.severity === filters.severity);
    }
    if (filters?.active_only) alarms = alarms.filter(a => a.status !== 'closed');
    if (filters?.limit) alarms = alarms.slice(0, filters.limit);
    return alarms;
  }
  const extra: Record<string, string> = {};
  if (filters?.status) extra.status = filters.status;
  if (filters?.severity) extra.severity = filters.severity;
  // Backend default limit is 100 — without active_only+limit the dashboard
  // only ever saw the newest 100 rows, so its "active" counts never matched
  // the KPI COUNT(*) (fix1). Active alarms are few (<=500 cap), so fetch
  // the full active set for counting; the feed still shows the newest 8.
  if (filters?.active_only) extra.active_only = 'true';
  if (filters?.limit) extra.limit = String(filters.limit);
  return apiFetch(`/alarms${scopeQuery(filters?.group, extra)}`);
}

// Blocker 5 (4 Des 2026): ringkasan alarm TANPA limit baris — satu sumber
// kebenaran untuk "alarm aktif". Menghitung dari `GET /alarms` (limit 100)
// memberi angka yang salah (25 vs 221 di Dashboard). Endpoint backend
// `GET /api/alarms/summary` menghitung COUNT(*) di DB.
export async function fetchAlarmSummary(group?: string): Promise<AlarmSummary> {
  if (USE_MOCK) {
    const alarms = getMockAlarms(group);
    return {
      active: alarms.filter((a) => a.status !== 'closed').length,
      critical: alarms.filter((a) => a.status !== 'closed' && a.severity === 'critical').length,
      unacked: alarms.filter((a) => a.status === 'active').length,
      closed: alarms.filter((a) => a.status === 'closed').length,
      olt_names: Array.from(new Set(alarms.map((a) => a.olt_name))).sort((a, b) => a.localeCompare(b)),
    };
  }
  return apiFetch(`/alarms/summary${scopeQuery(group)}`);
}

export async function acknowledgeAlarm(alarmId: string): Promise<void> {
  if (USE_MOCK) {
    const alarm = getMockAlarms().find(a => a.id === alarmId);
    if (alarm) {
      alarm.status = 'acknowledged';
      alarm.acknowledged_at = new Date().toISOString();
    }
    return;
  }
  await apiFetch(`/alarms/${alarmId}/acknowledge`, { method: 'POST' });
}

export async function closeAlarm(alarmId: string): Promise<void> {
  if (USE_MOCK) {
    const alarm = getMockAlarms().find(a => a.id === alarmId);
    if (alarm) {
      alarm.status = 'closed';
      alarm.closed_at = new Date().toISOString();
    }
    return;
  }
  await apiFetch(`/alarms/${alarmId}/close`, { method: 'POST' });
}

// --- Settings ---
export async function fetchThresholds(): Promise<Threshold> {
  if (USE_MOCK) return mockThreshold;
  return apiFetch('/settings/thresholds');
}

export async function updateThresholds(data: Partial<Threshold>): Promise<Threshold> {
  if (USE_MOCK) return { ...mockThreshold, ...data };
  return apiFetch('/settings/thresholds', { method: 'PUT', body: JSON.stringify(data) });
}

export async function fetchPollingInterval(): Promise<PollingInterval> {
  if (USE_MOCK) return mockPollingInterval;
  return apiFetch('/settings/polling');
}

export async function updatePollingInterval(data: Partial<PollingInterval>): Promise<PollingInterval> {
  if (USE_MOCK) return { ...mockPollingInterval, ...data };
  return apiFetch('/settings/polling', { method: 'PUT', body: JSON.stringify(data) });
}

// --- Penamaan Otomatis ONU ---
export interface AutoNamingSnapshot {
  region: string;
  fresh: boolean;
  error: string | null;
  secrets: number;
  active: number;
  age_seconds: number | null;
  fetched_at: string | null;
}

export interface AutoNamingConfig {
  id: string;
  enabled: boolean;
  interval_minutes: number;
  max_per_olt: number;
  last_run_at: string | null;
  last_run_summary: Record<string, unknown> | null;
  snapshots: AutoNamingSnapshot[] | null;
  save_broken_ips: string[] | null;
}

export async function fetchAutoNamingConfig(): Promise<AutoNamingConfig> {
  return apiFetch('/settings/auto-naming');
}

export async function updateAutoNamingConfig(data: Partial<AutoNamingConfig>): Promise<AutoNamingConfig> {
  return apiFetch('/settings/auto-naming', { method: 'PUT', body: JSON.stringify(data) });
}

// --- Otomatisasi terjadwal (toggle auto-apply rekonsiliasi nama + pruning) ---
export interface AutoApplyLastRun {
  id: string | null;
  started_at: string | null;
  finished_at: string | null;
  dry_run: boolean | null;
  status: string | null;
  total_updated: number | null;
  total_deleted: number | null;
  total_candidates: number | null;
  error: string | null;
}

export interface AutoApplyConfig {
  id: string;
  name_recon_auto_apply: boolean;
  pruning_auto_apply: boolean;
  updated_at: string | null;
  last_name_recon_run: AutoApplyLastRun | null;
  last_pruning_run: AutoApplyLastRun | null;
}

export async function fetchAutoApplyConfig(): Promise<AutoApplyConfig> {
  return apiFetch('/settings/auto-apply');
}

export async function updateAutoApplyConfig(data: Partial<AutoApplyConfig>): Promise<AutoApplyConfig> {
  return apiFetch('/settings/auto-apply', { method: 'PUT', body: JSON.stringify(data) });
}

export async function createOLT(data: Record<string, unknown>): Promise<OLTSummary> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 500));
    return {
      id: 'new-' + Date.now(),
      name: data.name as string,
      vendor: data.vendor as string,
      group: (data.group as string) || 'Ungrouped',
      ip_address: data.ip_address as string,
      status: 'unknown',
      total_onu: 0, online_onu: 0, offline_onu: 0, unknown_onu: 0, low_rx_onu: 0,
      cpu_usage: null, memory_usage: null, temperature: null, uptime: null,
      last_poll: new Date().toISOString(), pon_count: 0, active_alarms: 0,
      traffic_in_mbps: 0, traffic_out_mbps: 0,
    };
  }
  return apiFetch('/olts', { method: 'POST', body: JSON.stringify(data) });
}

export type OltTestProtocol = 'ssh' | 'telnet' | 'web' | 'snmp';

export type OltTestResult = {
  reachable: boolean;
  protocol: OltTestProtocol;
  vendor_hint: string | null;
  firmware: string | null;
  model: string | null;
  collector_supported: boolean;
  error: string | null;
};

export async function apiTestOltConnection(data: {
  ip_address: string;
  protocol: OltTestProtocol;
  port: number;
  username?: string;
  password?: string;
}): Promise<OltTestResult> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 800));
    return {
      reachable: true,
      protocol: data.protocol,
      vendor_hint: 'HSGQ-E04MID',
      firmware: 'HSGQ-E04ID_IR_V3.5.0ID_Rel',
      model: 'E04MID',
      collector_supported: true,
      error: null,
    };
  }
  return apiFetch('/olts/test-connection', { method: 'POST', body: JSON.stringify(data) });
}

export async function updateOLT(id: string, data: Record<string, unknown>): Promise<OLTSummary> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 300));
    const olt = getMockOLTs().find(o => o.id === id);
    return { ...(olt as OLTSummary), ...(data as Partial<OLTSummary>) };
  }
  return apiFetch(`/olts/${id}`, { method: 'PUT', body: JSON.stringify(data) });
}

export async function deleteOLT(id: string): Promise<{ message: string }> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 300));
    return { message: 'OLT dihapus' };
  }
  return apiFetch(`/olts/${id}`, { method: 'DELETE' });
}

// --- Telegram Notifications ---
export async function fetchTelegramConfig(): Promise<TelegramConfig> {
  if (USE_MOCK) return mockTelegramConfig;
  return apiFetch('/settings/telegram');
}

export async function updateTelegramConfig(data: Partial<TelegramConfig>): Promise<TelegramConfig> {
  if (USE_MOCK) return { ...mockTelegramConfig, ...data };
  return apiFetch('/settings/telegram', { method: 'PUT', body: JSON.stringify(data) });
}

export async function testTelegramNotification(): Promise<{ success: boolean; message: string }> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 600));
    return {
      success: true,
      message: 'Pesan pengujian berhasil dikirim ke grup Telegram NOC JOGLONET (-1002049182941)!',
    };
  }
  return apiFetch('/settings/telegram/test', { method: 'POST' });
}

export async function resendAlarmToTelegram(alarmId: string): Promise<{ success: boolean; message: string }> {
  if (USE_MOCK) {
    await new Promise(r => setTimeout(r, 400));
    return {
      success: true,
      message: `Alarm ${alarmId} berhasil diteruskan ke Telegram.`,
    };
  }
  return apiFetch(`/alarms/${alarmId}/notify-telegram`, { method: 'POST' });
}

// --- Provisioning ONU (Fase 2B #6 — Authorization Presets, HSGQ EPON) ---
// Preset = aturan (conditions) + template konfigurasi; diterapkan manual
// dengan preview + persetujuan eksplisit. TIDAK ada auto-apply di MVP.
// Template diterjemahkan ke CLI HSGQ: speed down -> egress cir, speed up ->
// ingress bandwidth, vlan -> mode tag (port 1, GE utama pelanggan).
export type PresetConditions = {
  pon?: number[] | null; sn_pattern?: string | null; onu_type?: string | null;
  name_pattern?: string | null;
};

export type PresetTemplate = {
  naming_pattern?: string | null; speed_down_kbps?: number | null;
  speed_up_kbps?: number | null; vlan?: number | null; zone?: string | null;
};

export type ProvisioningPreset = {
  id: string; name: string; description: string | null; olt_id: string | null;
  olt_name: string | null; conditions: PresetConditions; template: PresetTemplate;
  is_default: boolean; created_by: string | null; created_at: string; updated_at: string;
};

export type ProvisioningPresetInput = {
  name: string; description?: string | null; olt_id?: string | null;
  conditions?: PresetConditions; template?: PresetTemplate; is_default?: boolean;
};

export type MatchedOnu = {
  onu_id: string; pon_label: string; onu_index: number;
  serial_number: string | null; name: string | null; status: string;
  resolved_name: string | null; note: string | null;
};

export type PreviewOnu = {
  onu_id: string; pon_label: string; onu_index: number; onu_name: string | null;
  commands: string[]; before: Record<string, unknown>; after: Record<string, unknown>;
  skipped: boolean; skip_reason: string | null;
};

export type PreviewResult = {
  preset_id: string; preset_name: string; olt_id: string; olt_name: string;
  onus: PreviewOnu[]; warnings: string[];
};

export type ApplyOnuResult = {
  onu_id: string; pon_label: string; onu_index: number; onu_name: string | null;
  result: string; commands: string[]; error: string | null;
};

export type ApplyResult = {
  preset_id: string; preset_name: string; olt_id: string; olt_name: string;
  applied: number; failed: number; skipped: number; results: ApplyOnuResult[];
};

export type ProvisioningAuditRow = {
  id: string; preset_id: string | null; preset_name: string | null;
  olt_id: string | null; olt_name: string | null; onu_id: string | null;
  pon_label: string | null; onu_index: number | null; onu_name: string | null;
  action: string; detail: Record<string, unknown> | null; result: string;
  error: string | null; performed_by: string | null; created_at: string;
};

export async function fetchProvisioningPresets(oltId?: string): Promise<ProvisioningPreset[]> {
  const params = new URLSearchParams();
  if (oltId) params.set('olt_id', oltId);
  const qs = params.toString();
  return apiFetch(`/provisioning/presets${qs ? `?${qs}` : ''}`);
}

export async function createProvisioningPreset(data: ProvisioningPresetInput): Promise<ProvisioningPreset> {
  return apiFetch('/provisioning/presets', { method: 'POST', body: JSON.stringify(data) });
}

export async function updateProvisioningPreset(id: string, data: Partial<ProvisioningPresetInput>): Promise<ProvisioningPreset> {
  return apiFetch(`/provisioning/presets/${id}`, { method: 'PUT', body: JSON.stringify(data) });
}

export async function deleteProvisioningPreset(id: string): Promise<{ message: string }> {
  return apiFetch(`/provisioning/presets/${id}`, { method: 'DELETE' });
}

export async function fetchProvisioningMatch(presetId: string, oltId?: string): Promise<MatchedOnu[]> {
  const params = new URLSearchParams();
  if (oltId) params.set('olt_id', oltId);
  const qs = params.toString();
  return apiFetch(`/provisioning/presets/${presetId}/match${qs ? `?${qs}` : ''}`);
}

export async function previewProvisioningApply(presetId: string, onuIds: string[]): Promise<PreviewResult> {
  return apiFetch(`/provisioning/presets/${presetId}/preview`, {
    method: 'POST',
    body: JSON.stringify({ onu_ids: onuIds }),
  });
}

export async function applyProvisioningPreset(presetId: string, onuIds: string[]): Promise<ApplyResult> {
  return apiFetch(`/provisioning/presets/${presetId}/apply`, {
    method: 'POST',
    body: JSON.stringify({ onu_ids: onuIds }),
  });
}

export async function rebootProvisioningOnu(onuId: string): Promise<{ onu_id: string; pon_label: string; onu_index: number; onu_name: string | null; result: string; error: string | null; note?: string | null }> {
  return apiFetch(`/provisioning/onu/${onuId}/reboot`, { method: 'POST' });
}

export async function renameProvisioningOnu(onuId: string, body: { name: string; description?: string | null }): Promise<{ onu_id: string; pon_label: string; onu_index: number; onu_name: string | null; onu_name_old: string | null; onu_name_new: string | null; result: string; error: string | null }> {
  return apiFetch(`/provisioning/onu/${onuId}/rename`, { method: 'POST', body: JSON.stringify(body) });
}

export async function deleteProvisioningOnu(onuId: string, body: { confirm_name?: string } = {}): Promise<{ onu_id: string; pon_label: string; onu_index: number; onu_name: string | null; result: string; error: string | null; reregistered?: boolean | null; note?: string | null }> {
  return apiFetch(`/provisioning/onu/${onuId}/delete`, { method: 'POST', body: JSON.stringify(body) });
}

export async function fetchProvisioningAudit(filters: { preset_id?: string; olt_id?: string; onu_id?: string; result?: string; limit?: number } = {}): Promise<ProvisioningAuditRow[]> {
  const params = new URLSearchParams();
  if (filters.preset_id) params.set('preset_id', filters.preset_id);
  if (filters.olt_id) params.set('olt_id', filters.olt_id);
  if (filters.onu_id) params.set('onu_id', filters.onu_id);
  if (filters.result) params.set('result', filters.result);
  params.set('limit', String(filters.limit ?? 200));
  return apiFetch(`/provisioning/audit?${params.toString()}`);
}

// --- Super-admin panel (SaaS langkah 6) ---
export type SaasTenant = {
  id: string; slug: string; name: string; status: string;
  plan: string | null; plan_id: string | null;
  trial_ends_at: string | null; created_at: string | null;
  olt_count: number; onu_count: number; user_count: number;
};
export type SaasPlan = {
  id: string; name: string; max_olt: number | null; max_onu: number | null;
  price_monthly_idr: number; optical_retention_days: number;
};
export type SuperAdminAuditRow = {
  id: string; actor_email: string | null; tenant_id: string | null;
  action: string; detail: Record<string, unknown>; created_at: string | null;
};

export async function apiMe(): Promise<{ id: string; username: string; email?: string | null; role: 'admin' | 'viewer' | 'super_admin'; impersonated_by?: string | null }> {
  return apiFetch('/auth/me');
}
export async function apiListTenants(): Promise<SaasTenant[]> {
  return apiFetch('/super-admin/tenants');
}
export async function apiListPlans(): Promise<SaasPlan[]> {
  return apiFetch('/super-admin/plans');
}
export async function apiCreateTenant(body: {
  name: string; slug: string; plan: string;
  admin_email: string; admin_username: string; admin_password: string; trial_days: number;
}): Promise<SaasTenant> {
  return apiFetch('/super-admin/tenants', { method: 'POST', body: JSON.stringify(body) });
}
export async function apiPatchTenant(id: string, body: { status?: string; plan?: string; name?: string }): Promise<SaasTenant> {
  return apiFetch(`/super-admin/tenants/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
}
export async function apiResetTenantAdminPassword(id: string, password: string): Promise<{ success: boolean; message: string }> {
  return apiFetch(`/super-admin/tenants/${id}/reset-admin-password`, {
    method: 'POST', body: JSON.stringify({ password }),
  });
}
export async function apiImpersonateTenant(id: string): Promise<{
  success: boolean; tenant_slug: string; expires_minutes: number;
  user: { id: string; username: string; email?: string | null; role: 'admin' | 'viewer' | 'super_admin'; impersonated_by?: string | null };
}> {
  return apiFetch(`/super-admin/tenants/${id}/impersonate`, { method: 'POST' });
}
export async function apiSuperAdminAudit(limit = 50): Promise<SuperAdminAuditRow[]> {
  return apiFetch(`/super-admin/audit?limit=${limit}`);
}
