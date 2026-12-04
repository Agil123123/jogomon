'use client';

import { useState, useEffect, useCallback } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import { fetchPollingAudit, fetchAutoNamingAudit, fetchRxPredictions, fetchSla, downloadSlaCsv, fetchTraffic, downloadTrafficCsv, type PollingLog, type AutoNamingAudit, type RxPrediction, type SlaResponse, type TrafficResponse } from '@/lib/api';
import { useTranslation } from '@/lib/i18n';
import { useRouter } from 'next/navigation';
import { formatDateId, formatDateTimeId, friendlyNamingError, friendlySaveCode, decodeHtmlEntities } from '@/lib/utils';

const statusClass: Record<string, string> = {
  success: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20',
  partial: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
  failed: 'text-rose-300 bg-rose-400/10 border-rose-400/20',
};

// Status penamaan otomatis -> warna badge (mirip status polling).
const namingStatusClass: Record<string, string> = {
  renamed: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20',
  failed: 'text-rose-300 bg-rose-400/10 border-rose-400/20',
  save_failed: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
};

const sourceLabel: Record<string, string> = {
  pppoe: 'PPPoE',
  lci: 'LCI',
  'static-ip': 'Static IP',
};

// Risiko watchlist "Sinyal Melemah" -> warna badge.
const riskClass: Record<string, string> = {
  high: 'text-rose-300 bg-rose-400/10 border-rose-400/20',
  medium: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
};

export default function AuditPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const router = useRouter();
  const { t } = useTranslation();
  const [tab, setTab] = useState<'polling' | 'naming' | 'prediction' | 'sla' | 'traffic'>('polling');
  const [rows, setRows] = useState<PollingLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [protocol, setProtocol] = useState('all');
  const [status, setStatus] = useState('all');
  const [query, setQuery] = useState('');
  const [oltFilter, setOltFilter] = useState('all');
  const [error, setError] = useState<string | null>(null);
  // Penamaan otomatis
  const [namingRows, setNamingRows] = useState<AutoNamingAudit[]>([]);
  const [namingLoading, setNamingLoading] = useState(true);
  const [namingSource, setNamingSource] = useState('all');
  const [namingStatus, setNamingStatus] = useState('all');
  const [namingOlt, setNamingOlt] = useState('all');
  const [namingQuery, setNamingQuery] = useState('');
  const [namingError, setNamingError] = useState<string | null>(null);
  // Watchlist "Sinyal Melemah" — bukan prediksi putus.
  const [predRows, setPredRows] = useState<RxPrediction[]>([]);
  const [predLoading, setPredLoading] = useState(true);
  const [predRisk, setPredRisk] = useState('all');
  const [predQuery, setPredQuery] = useState('');
  const [predError, setPredError] = useState<string | null>(null);
  // Laporan SLA/QoS — dari tabel alarms (LOS + level-PON + OLT mati).
  const [slaData, setSlaData] = useState<SlaResponse | null>(null);
  const [slaLoading, setSlaLoading] = useState(true);
  const [slaError, setSlaError] = useState<string | null>(null);
  const [slaMode, setSlaMode] = useState<'7d' | '30d' | '90d' | 'month'>('30d');
  const [slaMonth, setSlaMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [slaGroup, setSlaGroup] = useState('all');
  const [slaCsvBusy, setSlaCsvBusy] = useState(false);
  const [slaCsvMsg, setSlaCsvMsg] = useState<string | null>(null);
  // Trafik per pelanggan (GB) — dari `onu_traffic_daily` (HSGQ saja).
  const [trafficData, setTrafficData] = useState<TrafficResponse | null>(null);
  const [trafficLoading, setTrafficLoading] = useState(true);
  const [trafficError, setTrafficError] = useState<string | null>(null);
  const [trafficMode, setTrafficMode] = useState<'7d' | '30d' | '90d' | 'month'>('7d');
  const [trafficMonth, setTrafficMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [trafficGroup, setTrafficGroup] = useState('all');
  const [trafficCsvBusy, setTrafficCsvBusy] = useState(false);
  const [trafficCsvMsg, setTrafficCsvMsg] = useState<string | null>(null);

  useEffect(() => { hydrate(); }, [hydrate]);
  const load = useCallback(async () => {
    try {
      setError(null);
      setRows(await fetchPollingAudit({
        protocol: protocol === 'all' ? undefined : protocol,
        status: status === 'all' ? undefined : status,
        limit: 200,
      }));
    } catch (e) { setError(e instanceof Error ? e.message : 'Gagal memuat audit log'); }
    finally { setLoading(false); }
  }, [protocol, status]);
  const loadNaming = useCallback(async () => {
    try {
      setNamingError(null);
      setNamingRows(await fetchAutoNamingAudit({
        source: namingSource === 'all' ? undefined : namingSource,
        status: namingStatus === 'all' ? undefined : namingStatus,
        limit: 200,
      }));
    } catch (e) { setNamingError(e instanceof Error ? e.message : t.auditNamingLoadError); }
    finally { setNamingLoading(false); }
  }, [namingSource, namingStatus, t]);
  const loadPrediction = useCallback(async () => {
    try {
      setPredError(null);
      setPredRows(await fetchRxPredictions({
        risk_level: predRisk === 'all' ? undefined : predRisk,
        limit: 200,
      }));
    } catch (e) { setPredError(e instanceof Error ? e.message : 'Gagal memuat watchlist'); }
    finally { setPredLoading(false); }
  }, [predRisk]);
  const loadSla = useCallback(async () => {
    try {
      setSlaError(null);
      setSlaData(await fetchSla({
        period: slaMode === 'month' ? undefined : slaMode,
        month: slaMode === 'month' ? slaMonth : undefined,
        group: slaGroup === 'all' ? undefined : slaGroup,
      }));
    } catch (e) { setSlaError(e instanceof Error ? e.message : 'Gagal memuat SLA'); }
    finally { setSlaLoading(false); }
  }, [slaMode, slaMonth, slaGroup]);
  const handleSlaCsv = useCallback(async () => {
    setSlaCsvBusy(true);
    setSlaCsvMsg(null);
    try {
      const file = await downloadSlaCsv({
        period: slaMode === 'month' ? undefined : slaMode,
        month: slaMode === 'month' ? slaMonth : undefined,
        group: slaGroup === 'all' ? undefined : slaGroup,
      });
      setSlaCsvMsg(`CSV terunduh: ${file}`);
    } catch (e) { setSlaCsvMsg(e instanceof Error ? e.message : 'Gagal mengunduh CSV'); }
    finally { setSlaCsvBusy(false); }
  }, [slaMode, slaMonth, slaGroup]);
  const loadTraffic = useCallback(async () => {
    try {
      setTrafficError(null);
      setTrafficData(await fetchTraffic({
        period: trafficMode === 'month' ? undefined : trafficMode,
        month: trafficMode === 'month' ? trafficMonth : undefined,
        group: trafficGroup === 'all' ? undefined : trafficGroup,
      }));
    } catch (e) { setTrafficError(e instanceof Error ? e.message : 'Gagal memuat trafik'); }
    finally { setTrafficLoading(false); }
  }, [trafficMode, trafficMonth, trafficGroup]);
  const handleTrafficCsv = useCallback(async () => {
    setTrafficCsvBusy(true);
    setTrafficCsvMsg(null);
    try {
      const file = await downloadTrafficCsv({
        period: trafficMode === 'month' ? undefined : trafficMode,
        month: trafficMode === 'month' ? trafficMonth : undefined,
        group: trafficGroup === 'all' ? undefined : trafficGroup,
      });
      setTrafficCsvMsg(`CSV terunduh: ${file}`);
    } catch (e) { setTrafficCsvMsg(e instanceof Error ? e.message : 'Gagal mengunduh CSV'); }
    finally { setTrafficCsvBusy(false); }
  }, [trafficMode, trafficMonth, trafficGroup]);
  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    load();
    loadNaming();
    loadPrediction();
    loadSla();
    loadTraffic();
    const timer = window.setInterval(() => { load(); loadNaming(); loadPrediction(); loadSla(); loadTraffic(); }, 30000);
    return () => window.clearInterval(timer);
  }, [hasHydrated, isAuthenticated, router, load, loadNaming, loadPrediction, loadSla, loadTraffic]);

  if (!hasHydrated || !isAuthenticated) return <MainLayout><div className="min-h-[60vh]" /></MainLayout>;
  const success = rows.filter(r => r.status === 'success').length;
  const failed = rows.filter(r => r.status === 'failed').length;
  const partial = rows.filter(r => r.status === 'partial').length;
  const oltOptions = Array.from(new Set(rows.map((r) => r.olt_name))).sort((a, b) => a.localeCompare(b));
  const visibleRows = rows.filter((r) => {
    if (oltFilter !== 'all' && r.olt_name !== oltFilter) return false;
    if (!query.trim()) return true;
    const needle = query.trim().toLowerCase();
    return r.olt_name.toLowerCase().includes(needle)
      || r.ip_address.toLowerCase().includes(needle)
      || (r.error_msg || '').toLowerCase().includes(needle);
  });
  // --- Penamaan otomatis ---
  const namingRenamed = namingRows.filter(r => r.status === 'renamed').length;
  const namingFailed = namingRows.filter(r => r.status === 'failed').length;
  const namingSaveFailed = namingRows.filter(r => r.status === 'save_failed').length;
  const namingReconstructed = namingRows.filter(r => r.reconstructed).length;
  const namingOltOptions = Array.from(new Set(namingRows.map((r) => r.olt_name))).sort((a, b) => a.localeCompare(b));
  const visibleNamingRows = namingRows.filter((r) => {
    if (namingOlt !== 'all' && r.olt_name !== namingOlt) return false;
    if (!namingQuery.trim()) return true;
    const needle = namingQuery.trim().toLowerCase();
    return r.olt_name.toLowerCase().includes(needle)
      || r.olt_ip.toLowerCase().includes(needle)
      || (r.old_name || '').toLowerCase().includes(needle)
      || r.new_name.toLowerCase().includes(needle);
  });
  // --- Sinyal Melemah ---
  const predHigh = predRows.filter(r => r.risk_level === 'high').length;
  const predMedium = predRows.filter(r => r.risk_level === 'medium').length;
  const visiblePredRows = predRows.filter((r) => {
    if (!predQuery.trim()) return true;
    const needle = predQuery.trim().toLowerCase();
    return (r.onu_name || '').toLowerCase().includes(needle)
      || r.olt_name.toLowerCase().includes(needle)
      || r.olt_ip.toLowerCase().includes(needle);
  });
  const refresh = () => { if (tab === 'polling') load(); else if (tab === 'naming') loadNaming(); else if (tab === 'sla') loadSla(); else if (tab === 'traffic') loadTraffic(); else loadPrediction(); };
  return (
    <MainLayout>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="page-title">{tab === 'polling' ? 'Audit Polling' : tab === 'naming' ? t.auditAutoNamingTitle : tab === 'sla' ? 'Laporan SLA / QoS' : tab === 'traffic' ? 'Trafik per Pelanggan' : 'Prediksi Sinyal Melemah'}</h1>
            <p className="page-subtitle">{tab === 'polling' ? 'Riwayat koneksi SSH dan SNMP setiap OLT' : tab === 'naming' ? t.auditAutoNamingSubtitle : tab === 'sla' ? 'Berapa lama pelanggan bisa internetan, berapa lama matinya, dan kenapa — per OLT, PON, dan ONU. Dihitung dari data alarm.' : tab === 'traffic' ? 'Berapa GB yang diunduh dan diunggah tiap pelanggan — per hari, minggu, dan bulan. Estimasi dari sampel polling.' : 'Sinyal melemah — bukan prediksi putus. Proyeksi dihitung jika tren berlanjut.'}</p>
          </div>
          <button onClick={refresh} className="rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary">Refresh</button>
        </div>
        <div className="flex gap-2" role="tablist" aria-label="Audit">
          <button role="tab" aria-selected={tab === 'polling'} onClick={() => setTab('polling')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'polling' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>{t.auditPollingTab}</button>
          <button role="tab" aria-selected={tab === 'naming'} onClick={() => setTab('naming')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'naming' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>{t.auditAutoNamingTab}</button>
          <button role="tab" aria-selected={tab === 'prediction'} onClick={() => setTab('prediction')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'prediction' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>Prediksi</button>
          <button role="tab" aria-selected={tab === 'sla'} onClick={() => setTab('sla')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'sla' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>SLA</button>
          <button role="tab" aria-selected={tab === 'traffic'} onClick={() => setTab('traffic')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'traffic' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>Trafik</button>
        </div>
        {tab === 'polling' ? (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
              <div className="panel p-4"><div className="label-caps text-text-muted">Log tampil</div><div className="mt-2 text-2xl font-mono">{rows.length}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Success</div><div className="mt-2 text-2xl font-mono text-emerald-300">{success}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Partial</div><div className="mt-2 text-2xl font-mono text-amber-300">{partial}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Failed</div><div className="mt-2 text-2xl font-mono text-rose-300">{failed}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Auto refresh</div><div className="mt-2 text-2xl font-mono">30s</div></div>
            </div>
            <div className="panel flex flex-wrap items-end gap-3 p-4">
              <div className="min-w-52 flex-1">
                <label htmlFor="audit-search" className="label-caps mb-1.5 block">Cari OLT / IP / Error</label>
                <input id="audit-search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Mis. TIRTOMULYO atau timeout…" className="noc-input" />
              </div>
              <div>
                <label htmlFor="audit-olt" className="label-caps mb-1.5 block">OLT</label>
                <select id="audit-olt" value={oltFilter} onChange={(e) => setOltFilter(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="all">Semua OLT</option>
                  {oltOptions.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              </div>
              <select value={protocol} onChange={e => setProtocol(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm"><option value="all">Semua protokol</option><option value="ssh">SSH</option><option value="snmp">SNMP</option></select>
              <select value={status} onChange={e => setStatus(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm"><option value="all">Semua status</option><option value="success">Success</option><option value="partial">Partial</option><option value="failed">Failed</option></select>
            </div>
            {error && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{error}</div>}
            <div className="panel overflow-hidden">
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">IP</th><th className="px-4 py-3">Protokol</th><th className="px-4 py-3">Status</th><th className="px-4 py-3">Durasi</th><th className="px-4 py-3">ONU</th><th className="px-4 py-3">Error</th></tr></thead><tbody className="divide-y divide-white/[.04]">{loading && !rows.length ? <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat audit log…</td></tr> : visibleRows.map(r => <tr key={r.id} className="hover:bg-white/[.02]"><td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{formatDateTimeId(r.created_at)}</td><td className="px-4 py-3 font-medium">{r.olt_name}</td><td className="px-4 py-3 font-mono text-xs text-text-secondary">{r.ip_address}</td><td className="px-4 py-3 font-mono uppercase text-xs">{r.protocol}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${statusClass[r.status] || ''}`}>{r.status}</span></td><td className="px-4 py-3 font-mono text-xs">{r.duration == null ? '—' : `${r.duration.toFixed(2)}s`}</td><td className="px-4 py-3 font-mono text-xs">{r.onu_count ?? '—'}</td><td className="max-w-[340px] px-4 py-3 text-xs text-rose-200/80">{r.error_msg || '—'}</td></tr>)}</tbody></table></div>
              {!loading && !visibleRows.length && <div className="p-10 text-center text-text-muted">Belum ada polling log yang cocok.</div>}
            </div>
          </>
        ) : tab === 'naming' ? (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
              <div className="panel p-4"><div className="label-caps text-text-muted">{t.auditNamingShown}</div><div className="mt-2 text-2xl font-mono">{namingRows.length}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">{t.auditNamingRenamed}</div><div className="mt-2 text-2xl font-mono text-emerald-300">{namingRenamed}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">{t.auditNamingFailed}</div><div className="mt-2 text-2xl font-mono text-rose-300">{namingFailed}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">{t.auditNamingSaveFailed}</div><div className="mt-2 text-2xl font-mono text-amber-300">{namingSaveFailed}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">{t.auditNamingReconstructed}</div><div className="mt-2 text-2xl font-mono">{namingReconstructed}</div></div>
            </div>
            <div className="panel flex flex-wrap items-end gap-3 p-4">
              <div className="min-w-52 flex-1">
                <label htmlFor="audit-naming-search" className="label-caps mb-1.5 block">{t.auditNamingSearch}</label>
                <input id="audit-naming-search" type="search" value={namingQuery} onChange={(e) => setNamingQuery(e.target.value)} placeholder={t.auditNamingSearchPlaceholder} className="noc-input" />
              </div>
              <div>
                <label htmlFor="audit-naming-olt" className="label-caps mb-1.5 block">OLT</label>
                <select id="audit-naming-olt" value={namingOlt} onChange={(e) => setNamingOlt(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="all">Semua OLT</option>
                  {namingOltOptions.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              </div>
              {/* Bonus (iii): filter status/sumber adalah server-side (refetch
                  via loadNaming), tapi tabel sempat menampilkan baris LAMA
                  (termasuk BERHASIL) selama refetch — visibleNamingRows
                  hanya memfilter OLT + query, bukan status. Kosongkan baris
                  + nyalakan loading saat filter berubah supaya yang tampil
                  adalah "Memuat…", bukan data basi. Auto-refresh 30 detik
                  tidak menyentuh filter, jadi tidak ada kedipan. */}
              <select value={namingSource} onChange={e => { setNamingRows([]); setNamingLoading(true); setNamingSource(e.target.value); }} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm" aria-label={t.auditNamingSource}><option value="all">{t.auditNamingAllSources}</option><option value="pppoe">PPPoE</option><option value="lci">LCI</option><option value="static-ip">Static IP</option></select>
              <select value={namingStatus} onChange={e => { setNamingRows([]); setNamingLoading(true); setNamingStatus(e.target.value); }} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm"><option value="all">{t.auditNamingAllStatuses}</option><option value="renamed">{t.auditNamingRenamed}</option><option value="failed">{t.auditNamingFailed}</option><option value="save_failed">{t.auditNamingSaveFailed}</option></select>
            </div>
            {namingError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{namingError}</div>}
            <div className="panel overflow-hidden">
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">{t.auditNamingPonOnu}</th><th className="px-4 py-3">{t.auditNamingOldName} → {t.auditNamingNewName}</th><th className="px-4 py-3">{t.auditNamingSource}</th><th className="px-4 py-3">Status / {t.auditNamingSave}</th></tr></thead><tbody className="divide-y divide-white/[.04]">{namingLoading && !namingRows.length ? <tr><td colSpan={6} className="px-4 py-10 text-center text-text-muted">{t.auditNamingLoading}</td></tr> : visibleNamingRows.map(r => <tr key={r.id} className="hover:bg-white/[.02]"><td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{formatDateTimeId(r.created_at)}</td><td className="px-4 py-3 font-medium">{r.olt_name}<div className="font-mono text-xs text-text-muted">{r.olt_ip}</div></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">PON {r.pon_label} · ONU {r.onu_id}</td><td className="px-4 py-3"><span className="text-text-muted">{decodeHtmlEntities(r.old_name) || '—'}</span><span className="mx-2 text-text-muted">→</span><span className="font-medium">{decodeHtmlEntities(r.new_name)}</span>{r.reconstructed && <span title={r.error || undefined} className="ml-2 rounded border border-amber-400/20 bg-amber-400/10 px-2 py-0.5 font-mono text-[.65rem] uppercase text-amber-300">{t.auditNamingReconstructed}</span>}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{sourceLabel[r.source] || r.source}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${namingStatusClass[r.status] || ''}`}>{r.status === 'renamed' ? t.auditNamingRenamed : r.status === 'failed' ? t.auditNamingFailed : t.auditNamingSaveFailed}</span><div className="mt-1 font-mono text-xs text-text-muted">{r.save_ok == null ? '—' : r.save_ok ? `✓ ${friendlySaveCode(r.save_code)}` : '✗'}</div>{r.status !== 'renamed' && r.error && <div className="mt-1 max-w-[240px] text-xs text-rose-200/80" title={r.error}>{friendlyNamingError(r.error)}</div>}</td></tr>)}</tbody></table></div>
              {!namingLoading && !visibleNamingRows.length && <div className="p-10 text-center text-text-muted">{t.auditNamingNoRows}</div>}
            </div>
          </>
        ) : tab === 'sla' ? (
          <>
            <div className="panel flex flex-wrap items-end gap-3 p-4">
              <div>
                <label htmlFor="sla-period" className="label-caps mb-1.5 block">Periode</label>
                <select id="sla-period" value={slaMode} onChange={(e) => setSlaMode(e.target.value as '7d' | '30d' | '90d' | 'month')} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="7d">7 hari terakhir</option>
                  <option value="30d">30 hari terakhir</option>
                  <option value="90d">90 hari terakhir</option>
                  <option value="month">Bulan tertentu</option>
                </select>
              </div>
              {slaMode === 'month' && (
                <div>
                  <label htmlFor="sla-month" className="label-caps mb-1.5 block">Bulan</label>
                  <input id="sla-month" type="month" value={slaMonth} onChange={(e) => setSlaMonth(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm" />
                </div>
              )}
              <div>
                <label htmlFor="sla-group" className="label-caps mb-1.5 block">Area</label>
                <select id="sla-group" value={slaGroup} onChange={(e) => setSlaGroup(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="all">Semua area</option>
                  <option value="Klaten">Klaten</option>
                  <option value="Kebumen">Kebumen</option>
                </select>
              </div>
              <button onClick={handleSlaCsv} disabled={slaCsvBusy} className="rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary disabled:opacity-50">
                {slaCsvBusy ? 'Mengunduh…' : 'Unduh CSV (Kominfo)'}
              </button>
              {slaCsvMsg && <span className="text-xs text-text-muted">{slaCsvMsg}</span>}
            </div>
            {slaError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{slaError}</div>}
            {slaLoading && !slaData ? (
              <div className="panel p-10 text-center text-text-muted">Memuat laporan SLA…</div>
            ) : slaData && (
              <>
                {slaData.fleet.uptime_pct == null && (
                  <div className="rounded-md border border-amber-400/20 bg-amber-400/10 p-4 text-sm text-amber-200">Periode ini ({slaData.period.label}) seluruhnya sebelum tanggal reset SLA (2 Des 2026), jadi tidak ada data SLA untuk periode ini. Perhitungan SLA dimulai dari 2 Des 2026. Laporan November 2026 yang sudah diekspor tersimpan di file CSV.</div>
                )}
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                  <div className="panel p-4"><div className="label-caps text-text-muted">Layanan normal (uptime)</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.uptime_pct != null ? `${slaData.fleet.uptime_pct.toFixed(2)}%` : '—'}</div><div className="mt-1 text-xs text-text-muted">Kalau waktu OLT mati tidak dihitung: {slaData.fleet.uptime_pct_excl_olt_down != null ? `${slaData.fleet.uptime_pct_excl_olt_down.toFixed(2)}%` : '—'}</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Total waktu mati</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.downtime_hours.toLocaleString('id-ID', { maximumFractionDigits: 0 })} jam</div><div className="mt-1 text-xs text-text-muted">{slaData.fleet.onu_count.toLocaleString('id-ID')} ONU · {slaData.period.label}</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Rata-rata perbaikan (MTTR)</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.mttr_los_mean_min != null ? `${slaData.fleet.mttr_los_mean_min.toFixed(1)} mnt` : '—'}</div><div className="mt-1 text-xs text-text-muted">Paling sering (nilai tengah): {slaData.fleet.mttr_los_median_min != null ? `${slaData.fleet.mttr_los_median_min.toFixed(1)} mnt` : '—'} · dari {slaData.fleet.mttr_los_closed_count.toLocaleString('id-ID')} kejadian yang sudah pulih</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Kejadian putus (LOS)</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.incidents_los.toLocaleString('id-ID')}</div><div className="mt-1 text-xs text-text-muted">Masih putus sekarang: {slaData.fleet.active_los.toLocaleString('id-ID')}</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">OLT mati</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.incidents_olt_unreachable.toLocaleString('id-ID')}</div><div className="mt-1 text-xs text-text-muted">Rata-rata perbaikan: {slaData.fleet.mttr_olt_down_mean_min != null ? `${slaData.fleet.mttr_olt_down_mean_min.toFixed(1)} mnt` : '—'}</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Waktu sinyal lemah</div><div className="mt-2 text-2xl font-mono">{slaData.fleet.degraded_hours.toLocaleString('id-ID', { maximumFractionDigits: 0 })} jam</div><div className="mt-1 text-xs text-text-muted">{slaData.fleet.incidents_high_attenuation.toLocaleString('id-ID')} kejadian · ONU tetap online, bukan waktu mati</div></div>
                </div>
                <div className="panel p-4">
                  <p className="text-sm text-text-secondary">Perhitungan SLA dimulai dari 2 Des 2026 (reset). Alarm sebelum tanggal itu tidak dihitung. Waktu mati dihitung dari saat pelanggan putus sampai pulih — termasuk saat satu PON atau satu OLT mati. Kalau ada dua alarm yang waktunya bersamaan, dihitung sekali saja. Rata-rata perbaikan dihitung dari waktu putus sampai pulih. Sinyal lemah bukan waktu mati — pelanggannya masih online. Angka &lsquo;Uptime tanpa OLT mati&rsquo; menunjukkan seberapa andal fiber dan ONU-nya saja, tanpa pengaruh OLT yang tidak bisa dihubungi. Angka sebelum 25 Nov 2026 kemungkinan kurang lengkap (saat itu baru ~320 ONU/hari yang terpantau).</p>
                </div>
                <div className="panel overflow-hidden">
                  <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Per OLT — diurutkan uptime terendah</div>
                  <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">OLT</th><th className="px-4 py-3">Area</th><th className="px-4 py-3">ONU</th><th className="px-4 py-3">Uptime</th><th className="px-4 py-3">Uptime tanpa OLT mati</th><th className="px-4 py-3">Waktu mati</th><th className="px-4 py-3">Kejadian</th></tr></thead><tbody className="divide-y divide-white/[.04]">{slaData.by_olt.map(o => <tr key={o.olt_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{o.olt_name}<div className="font-mono text-xs text-text-muted">{o.olt_ip}</div></td><td className="px-4 py-3">{o.group}</td><td className="px-4 py-3 font-mono text-xs">{o.onu_count}</td><td className={`px-4 py-3 font-mono text-xs ${o.uptime_pct < 90 ? 'text-rose-300' : o.uptime_pct < 97 ? 'text-amber-300' : 'text-emerald-300'}`}>{o.uptime_pct.toFixed(2)}%</td><td className="px-4 py-3 font-mono text-xs">{o.uptime_pct_excl_olt_down != null ? `${o.uptime_pct_excl_olt_down.toFixed(2)}%` : '—'}</td><td className="px-4 py-3 font-mono text-xs">{o.downtime_hours.toLocaleString('id-ID', { maximumFractionDigits: 1 })} jam</td><td className="px-4 py-3 font-mono text-xs">{o.incidents.toLocaleString('id-ID')}</td></tr>)}</tbody></table></div>
                </div>
                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="panel overflow-hidden">
                    <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">ONU dengan uptime terendah</div>
                    {/* Polish #15: angka yang sama persis (mis. ~58 jam, uptime 0%)
                        BUKAN placeholder — ONU ini mati selama seluruh jendela SLA
                        sejak baseline 2 Des 2026 (1 kejadian, tidak pernah online
                        dalam periode; umumnya ONU IDLE/tidak dipakai). */}
                    <div className="border-b border-white/[.06] bg-amber-400/5 px-4 py-2 text-xs leading-relaxed text-amber-200/90">Angka yang sama persis di bawah ini bukan placeholder: ONU-ONU ini mati selama seluruh jendela SLA sejak baseline 2 Des 2026 (uptime 0%, umumnya 1 kejadian) — mereka tidak pernah online dalam periode itu, kemungkinan ONU tidak dipakai (IDLE).</div>
                    <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[520px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">ONU</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">Uptime</th><th className="px-4 py-3">Waktu mati</th><th className="px-4 py-3">Penyebab</th></tr></thead><tbody className="divide-y divide-white/[.04]">{slaData.worst_onu.map(w => <tr key={w.onu_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{decodeHtmlEntities(w.onu_name) || '—'}{w.likely_idle && <div className="font-mono text-xs text-amber-300">kemungkinan tidak dipakai</div>}</td><td className="px-4 py-3 font-medium">{w.olt_name}<div className="font-mono text-xs text-text-muted">PON {w.pon_label}</div></td><td className="px-4 py-3 font-mono text-xs text-rose-300">{w.uptime_pct.toFixed(2)}%</td><td className="px-4 py-3 font-mono text-xs">{w.downtime_hours.toFixed(1)} jam</td><td className="px-4 py-3 text-xs">{w.top_reason}<div className="font-mono text-xs text-text-muted">{w.incidents} kejadian</div></td></tr>)}</tbody></table></div>
                  </div>
                  <div className="panel overflow-hidden">
                    <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Waktu mati per penyebab</div>
                    <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[420px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Penyebab</th><th className="px-4 py-3">Kejadian</th><th className="px-4 py-3">Waktu mati</th></tr></thead><tbody className="divide-y divide-white/[.04]">{slaData.by_reason.map(r => <tr key={r.reason} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{r.reason}</td><td className="px-4 py-3 font-mono text-xs">{r.incidents.toLocaleString('id-ID')}</td><td className="px-4 py-3 font-mono text-xs">{r.downtime_hours.toLocaleString('id-ID', { maximumFractionDigits: 1 })} jam</td></tr>)}</tbody></table></div>
                  </div>
                </div>
                <div className="panel overflow-hidden">
                  <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Per area</div>
                  <div className="overflow-auto"><table className="w-full min-w-[520px] text-left text-sm"><thead className="border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Area</th><th className="px-4 py-3">ONU</th><th className="px-4 py-3">Uptime</th><th className="px-4 py-3">Uptime tanpa OLT mati</th><th className="px-4 py-3">Waktu mati</th><th className="px-4 py-3">Kejadian</th></tr></thead><tbody className="divide-y divide-white/[.04]">{slaData.by_area.map(a => <tr key={a.area} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{a.area}</td><td className="px-4 py-3 font-mono text-xs">{a.onu_count}</td><td className="px-4 py-3 font-mono text-xs">{a.uptime_pct.toFixed(2)}%</td><td className="px-4 py-3 font-mono text-xs">{a.uptime_pct_excl_olt_down != null ? `${a.uptime_pct_excl_olt_down.toFixed(2)}%` : '—'}</td><td className="px-4 py-3 font-mono text-xs">{a.downtime_hours.toLocaleString('id-ID', { maximumFractionDigits: 1 })} jam</td><td className="px-4 py-3 font-mono text-xs">{a.incidents.toLocaleString('id-ID')}</td></tr>)}</tbody></table></div>
                </div>
                <details className="panel p-4">
                  <summary className="cursor-pointer font-mono text-xs uppercase tracking-wider text-text-secondary">Cara menghitung angka di atas (lengkap)</summary>
                  <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-text-secondary">
                    {slaData.notes.map((n, i) => <li key={i}>{n}</li>)}
                  </ul>
                </details>
              </>
            )}
          </>
        ) : tab === 'traffic' ? (
          <>
            <div className="panel flex flex-wrap items-end gap-3 p-4">
              <div>
                <label htmlFor="traffic-period" className="label-caps mb-1.5 block">Periode</label>
                <select id="traffic-period" value={trafficMode} onChange={(e) => setTrafficMode(e.target.value as '7d' | '30d' | '90d' | 'month')} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="7d">7 hari terakhir</option>
                  <option value="30d">30 hari terakhir</option>
                  <option value="90d">90 hari terakhir</option>
                  <option value="month">Bulan tertentu</option>
                </select>
              </div>
              {trafficMode === 'month' && (
                <div>
                  <label htmlFor="traffic-month" className="label-caps mb-1.5 block">Bulan</label>
                  <input id="traffic-month" type="month" value={trafficMonth} onChange={(e) => setTrafficMonth(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm" />
                </div>
              )}
              <div>
                <label htmlFor="traffic-group" className="label-caps mb-1.5 block">Area</label>
                <select id="traffic-group" value={trafficGroup} onChange={(e) => setTrafficGroup(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm">
                  <option value="all">Semua area</option>
                  <option value="Klaten">Klaten</option>
                  <option value="Kebumen">Kebumen</option>
                </select>
              </div>
              <button onClick={handleTrafficCsv} disabled={trafficCsvBusy} className="rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary disabled:opacity-50">
                {trafficCsvBusy ? 'Mengunduh…' : 'Unduh CSV'}
              </button>
              {trafficCsvMsg && <span className="text-xs text-text-muted">{trafficCsvMsg}</span>}
            </div>
            {trafficError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{trafficError}</div>}
            {trafficLoading && !trafficData ? (
              <div className="panel p-10 text-center text-text-muted">Memuat laporan trafik…</div>
            ) : trafficData && (
              <>
                {trafficData.fleet.customers_with_data === 0 && (
                  <div className="rounded-md border border-amber-400/20 bg-amber-400/10 p-4 text-sm text-amber-200">Periode ini ({trafficData.period.label}) belum ada data trafik per pelanggan. Data mulai dikumpulkan 2 Des 2026 — pilih periode yang mencakup tanggal itu atau sesudahnya.</div>
                )}
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                  <div className="panel p-4"><div className="label-caps text-text-muted">Total download</div><div className="mt-2 text-2xl font-mono">{trafficData.fleet.download_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</div><div className="mt-1 text-xs text-text-muted">Yang diunduh pelanggan</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Total upload</div><div className="mt-2 text-2xl font-mono">{trafficData.fleet.upload_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</div><div className="mt-1 text-xs text-text-muted">Yang diunggah pelanggan</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Total trafik</div><div className="mt-2 text-2xl font-mono">{trafficData.fleet.total_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</div><div className="mt-1 text-xs text-text-muted">{trafficData.period.label}</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Pelanggan dengan data</div><div className="mt-2 text-2xl font-mono">{trafficData.fleet.customers_with_data.toLocaleString('id-ID')}</div><div className="mt-1 text-xs text-text-muted">dari {trafficData.fleet.total_customers.toLocaleString('id-ID')} pelanggan</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Rata-rata per pelanggan</div><div className="mt-2 text-2xl font-mono">{trafficData.fleet.avg_gb_per_customer.toLocaleString('id-ID', { maximumFractionDigits: 3 })} GB</div><div className="mt-1 text-xs text-text-muted">Yang punya data saja</div></div>
                  <div className="panel p-4"><div className="label-caps text-text-muted">Cakupan data</div><div className="mt-2 text-lg font-mono">{formatDateId(trafficData.fleet.coverage_first)}</div><div className="mt-1 text-xs text-text-muted">s.d. {formatDateTimeId(trafficData.fleet.coverage_last)} WIB</div></div>
                </div>
                <div className="panel p-4">
                  <p className="text-sm text-text-secondary">GB dihitung dari counter SNMP per-ONU di OLT HSGQ — byte = rate sesaat × selang antar sampel polling (sekitar 140 detik). Angka ini estimasi, bukan angka billing. Data mulai 2 Des 2026; hari pertama bersifat parsial. Pelanggan di OLT VSOL, HIOSO, dan C-Data belum masuk laporan ini karena perangkatnya tidak menyediakan counter trafik per-ONU.</p>
                </div>
                {/* Polish #24 (sisa): catatan penghapusan data JANGAN disembunyikan
                    di disclosure "CARA MENGHITUNG GB" (collapsed) — tampilkan
                    sebagai banner amber di atas tabel supaya langsung terbaca.
                    Teks catatan berasal dari API (traffic.py) agar tetap akurat;
                    di sini hanya difilter catatan yang menyebut penghapusan. */}
                {trafficData.notes.filter((n) => n.includes('dihapus')).map((n, i) => (
                  <div key={i} className="rounded-md border border-amber-400/20 bg-amber-400/10 p-4 text-sm text-amber-200"><span className="font-semibold">Catatan data: </span>{n}</div>
                ))}
                <div className="panel overflow-hidden">
                  <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Pelanggan terberat — diurutkan total GB terbanyak</div>
                  <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Pelanggan</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">PON</th><th className="px-4 py-3">Download</th><th className="px-4 py-3">Upload</th><th className="px-4 py-3">Total</th><th className="px-4 py-3">Rate saat ini</th></tr></thead><tbody className="divide-y divide-white/[.04]">{trafficData.top_talkers.map(t => <tr key={t.onu_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{decodeHtmlEntities(t.onu_name) || '—'}<div className="font-mono text-xs text-text-muted">ONU {t.onu_index} · {t.status}</div></td><td className="px-4 py-3 font-medium">{t.olt_name}<div className="font-mono text-xs text-text-muted">{t.olt_ip}</div></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">PON {t.pon_label}</td><td className="px-4 py-3 font-mono text-xs">{t.download_gb.toLocaleString('id-ID', { maximumFractionDigits: 3 })} GB</td><td className="px-4 py-3 font-mono text-xs">{t.upload_gb.toLocaleString('id-ID', { maximumFractionDigits: 3 })} GB</td><td className="px-4 py-3 font-mono text-xs font-semibold">{t.total_gb.toLocaleString('id-ID', { maximumFractionDigits: 3 })} GB</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{t.rate_out_mbps == null && t.rate_in_mbps == null ? '—' : <>Unduh {t.rate_out_mbps == null ? '—' : `${t.rate_out_mbps.toFixed(1)} Mbps`} · Unggah {t.rate_in_mbps == null ? '—' : `${t.rate_in_mbps.toFixed(1)} Mbps`}</>}</td></tr>)}</tbody></table></div>
                  {!trafficData.top_talkers.length && <div className="p-10 text-center text-text-muted">Belum ada pelanggan dengan data trafik di periode ini.</div>}
                </div>
                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="panel overflow-hidden">
                    <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Per OLT — diurutkan total GB terbanyak</div>
                    <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[520px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">OLT</th><th className="px-4 py-3">Area</th><th className="px-4 py-3">Pelanggan</th><th className="px-4 py-3">Download</th><th className="px-4 py-3">Upload</th><th className="px-4 py-3">Total</th></tr></thead><tbody className="divide-y divide-white/[.04]">{trafficData.by_olt.map(o => <tr key={o.olt_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{o.olt_name}<div className="font-mono text-xs text-text-muted">{o.olt_ip}</div></td><td className="px-4 py-3">{o.group}</td><td className="px-4 py-3 font-mono text-xs">{o.customers_with_data.toLocaleString('id-ID')} / {o.total_customers.toLocaleString('id-ID')}</td><td className="px-4 py-3 font-mono text-xs">{o.download_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs">{o.upload_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs font-semibold">{o.total_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td></tr>)}</tbody></table></div>
                  </div>
                  <div className="panel overflow-hidden">
                    <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Per hari</div>
                    <div className="max-h-[40vh] overflow-auto"><table className="w-full min-w-[420px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Tanggal</th><th className="px-4 py-3">Download</th><th className="px-4 py-3">Upload</th><th className="px-4 py-3">Total</th></tr></thead><tbody className="divide-y divide-white/[.04]">{trafficData.daily.map(d => <tr key={d.day} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{new Date(d.day + 'T00:00:00').toLocaleDateString('id-ID', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' })}</td><td className="px-4 py-3 font-mono text-xs">{d.download_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs">{d.upload_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs font-semibold">{d.total_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td></tr>)}</tbody></table></div>
                  </div>
                </div>
                <div className="panel overflow-hidden">
                  <div className="border-b border-white/[.06] px-4 py-3 font-mono text-[.65rem] uppercase tracking-wider text-text-muted">Per area</div>
                  <div className="overflow-auto"><table className="w-full min-w-[520px] text-left text-sm"><thead className="border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Area</th><th className="px-4 py-3">Pelanggan</th><th className="px-4 py-3">Download</th><th className="px-4 py-3">Upload</th><th className="px-4 py-3">Total</th></tr></thead><tbody className="divide-y divide-white/[.04]">{trafficData.by_area.map(a => <tr key={a.area} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{a.area}</td><td className="px-4 py-3 font-mono text-xs">{a.customers_with_data.toLocaleString('id-ID')} / {a.total_customers.toLocaleString('id-ID')}</td><td className="px-4 py-3 font-mono text-xs">{a.download_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs">{a.upload_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td><td className="px-4 py-3 font-mono text-xs font-semibold">{a.total_gb.toLocaleString('id-ID', { maximumFractionDigits: 2 })} GB</td></tr>)}</tbody></table></div>
                </div>
                <details className="panel p-4">
                  <summary className="cursor-pointer font-mono text-xs uppercase tracking-wider text-text-secondary">Cara menghitung angka di atas (lengkap)</summary>
                  <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-text-secondary">
                    {trafficData.notes.map((n, i) => <li key={i}>{n}</li>)}
                  </ul>
                </details>
              </>
            )}
          </>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="panel p-4"><div className="label-caps text-text-muted">ONU di watchlist</div><div className="mt-2 text-2xl font-mono">{predRows.length}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Risiko tinggi</div><div className="mt-2 text-2xl font-mono text-rose-300">{predHigh}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Risiko medium</div><div className="mt-2 text-2xl font-mono text-amber-300">{predMedium}</div></div>
              <div className="panel p-4"><div className="label-caps text-text-muted">Auto refresh</div><div className="mt-2 text-2xl font-mono">30s</div></div>
            </div>
            <div className="panel p-4">
              <p className="text-sm text-text-secondary">Sinyal melemah — bukan prediksi putus. Proyeksi dihitung jika tren berlanjut. Cek fiber/konektor ONU di bawah sebelum Rx masuk ambang warning (-27 dBm).</p>
            </div>
            <div className="panel flex flex-wrap items-end gap-3 p-4">
              <div className="min-w-52 flex-1">
                <label htmlFor="audit-pred-search" className="label-caps mb-1.5 block">Cari ONU / OLT / IP</label>
                <input id="audit-pred-search" type="search" value={predQuery} onChange={(e) => setPredQuery(e.target.value)} placeholder="Mis. nama pelanggan atau OLT…" className="noc-input" />
              </div>
              <select value={predRisk} onChange={e => setPredRisk(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm" aria-label="Risiko"><option value="all">Semua risiko</option><option value="high">Risiko tinggi</option><option value="medium">Risiko medium</option></select>
            </div>
            {predError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{predError}</div>}
            <div className="panel overflow-hidden">
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">ONU</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">PON</th><th className="px-4 py-3">Rx sekarang</th><th className="px-4 py-3">Slope</th><th className="px-4 py-3">Proyeksi tembus -27</th><th className="px-4 py-3">Risiko</th><th className="px-4 py-3">Data</th></tr></thead><tbody className="divide-y divide-white/[.04]">{predLoading && !predRows.length ? <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat watchlist…</td></tr> : visiblePredRows.map(r => <tr key={r.onu_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{decodeHtmlEntities(r.onu_name) || '—'}</td><td className="px-4 py-3 font-medium">{r.olt_name}<div className="font-mono text-xs text-text-muted">{r.olt_ip}</div></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">PON {r.pon_label}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.current_rx == null ? '—' : `${r.current_rx.toFixed(2)} dBm`}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.slope_db_per_day == null ? '—' : `${r.slope_db_per_day > 0 ? '+' : ''}${r.slope_db_per_day.toFixed(2)} dB/hari`}</td><td className="px-4 py-3 text-xs">{r.current_rx != null && r.current_rx < -27 ? 'Sudah di bawah -27 dBm' : r.projected_cross_date ? <>{formatDateId(r.projected_cross_date)}<div className="font-mono text-xs text-text-muted">dalam {r.days_to_threshold != null ? r.days_to_threshold.toFixed(1) : '—'} hari, jika tren berlanjut</div></> : '—'}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${riskClass[r.risk_level] || ''}`}>{r.risk_level === 'high' ? 'Tinggi' : 'Medium'}</span></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.data_days} hari</td></tr>)}</tbody></table></div>
              {!predLoading && !visiblePredRows.length && <div className="p-10 text-center text-text-muted">Tidak ada ONU di watchlist Sinyal Melemah.</div>}
            </div>
          </>
        )}
      </div>
    </MainLayout>
  );
}
