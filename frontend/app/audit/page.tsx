'use client';

import { useState, useEffect, useCallback } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import { fetchPollingAudit, fetchAutoNamingAudit, fetchRxPredictions, type PollingLog, type AutoNamingAudit, type RxPrediction } from '@/lib/api';
import { useTranslation } from '@/lib/i18n';
import { useRouter } from 'next/navigation';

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
  const [tab, setTab] = useState<'polling' | 'naming' | 'prediction'>('polling');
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
  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    load();
    loadNaming();
    loadPrediction();
    const timer = window.setInterval(() => { load(); loadNaming(); loadPrediction(); }, 30000);
    return () => window.clearInterval(timer);
  }, [hasHydrated, isAuthenticated, router, load, loadNaming, loadPrediction]);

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
  const refresh = () => { if (tab === 'polling') load(); else if (tab === 'naming') loadNaming(); else loadPrediction(); };
  return (
    <MainLayout>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="page-title">{tab === 'polling' ? 'Audit Polling' : tab === 'naming' ? t.auditAutoNamingTitle : 'Prediksi Sinyal Melemah'}</h1>
            <p className="page-subtitle">{tab === 'polling' ? 'Riwayat koneksi SSH dan SNMP setiap OLT' : tab === 'naming' ? t.auditAutoNamingSubtitle : 'Sinyal melemah — bukan prediksi putus. Proyeksi dihitung jika tren berlanjut.'}</p>
          </div>
          <button onClick={refresh} className="rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary">Refresh</button>
        </div>
        <div className="flex gap-2" role="tablist" aria-label="Audit">
          <button role="tab" aria-selected={tab === 'polling'} onClick={() => setTab('polling')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'polling' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>{t.auditPollingTab}</button>
          <button role="tab" aria-selected={tab === 'naming'} onClick={() => setTab('naming')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'naming' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>{t.auditAutoNamingTab}</button>
          <button role="tab" aria-selected={tab === 'prediction'} onClick={() => setTab('prediction')} className={`rounded-md border px-4 py-2 font-mono text-xs uppercase tracking-wider ${tab === 'prediction' ? 'border-white/10 bg-surface-2 text-text-primary' : 'border-transparent text-text-muted hover:text-text-primary'}`}>Prediksi</button>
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
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">IP</th><th className="px-4 py-3">Protokol</th><th className="px-4 py-3">Status</th><th className="px-4 py-3">Durasi</th><th className="px-4 py-3">ONU</th><th className="px-4 py-3">Error</th></tr></thead><tbody className="divide-y divide-white/[.04]">{loading && !rows.length ? <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat audit log…</td></tr> : visibleRows.map(r => <tr key={r.id} className="hover:bg-white/[.02]"><td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{new Date(r.created_at).toLocaleString('id-ID')}</td><td className="px-4 py-3 font-medium">{r.olt_name}</td><td className="px-4 py-3 font-mono text-xs text-text-secondary">{r.ip_address}</td><td className="px-4 py-3 font-mono uppercase text-xs">{r.protocol}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${statusClass[r.status] || ''}`}>{r.status}</span></td><td className="px-4 py-3 font-mono text-xs">{r.duration == null ? '—' : `${r.duration.toFixed(2)}s`}</td><td className="px-4 py-3 font-mono text-xs">{r.onu_count ?? '—'}</td><td className="max-w-[340px] px-4 py-3 text-xs text-rose-200/80">{r.error_msg || '—'}</td></tr>)}</tbody></table></div>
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
              <select value={namingSource} onChange={e => setNamingSource(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm" aria-label={t.auditNamingSource}><option value="all">{t.auditNamingAllSources}</option><option value="pppoe">PPPoE</option><option value="lci">LCI</option><option value="static-ip">Static IP</option></select>
              <select value={namingStatus} onChange={e => setNamingStatus(e.target.value)} className="rounded-md border border-white/10 bg-surface-2 px-3 py-2 text-sm"><option value="all">{t.auditNamingAllStatuses}</option><option value="renamed">{t.auditNamingRenamed}</option><option value="failed">{t.auditNamingFailed}</option><option value="save_failed">{t.auditNamingSaveFailed}</option></select>
            </div>
            {namingError && <div className="rounded-md border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-200">{namingError}</div>}
            <div className="panel overflow-hidden">
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-surface-1 font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">{t.auditNamingPonOnu}</th><th className="px-4 py-3">{t.auditNamingOldName} → {t.auditNamingNewName}</th><th className="px-4 py-3">{t.auditNamingSource}</th><th className="px-4 py-3">Status / {t.auditNamingSave}</th></tr></thead><tbody className="divide-y divide-white/[.04]">{namingLoading && !namingRows.length ? <tr><td colSpan={6} className="px-4 py-10 text-center text-text-muted">{t.auditNamingLoading}</td></tr> : visibleNamingRows.map(r => <tr key={r.id} className="hover:bg-white/[.02]"><td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{new Date(r.created_at).toLocaleString('id-ID')}</td><td className="px-4 py-3 font-medium">{r.olt_name}<div className="font-mono text-xs text-text-muted">{r.olt_ip}</div></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">PON {r.pon_label} · ONU {r.onu_id}</td><td className="px-4 py-3"><span className="text-text-muted">{r.old_name || '—'}</span><span className="mx-2 text-text-muted">→</span><span className="font-medium">{r.new_name}</span>{r.reconstructed && <span title={r.error || undefined} className="ml-2 rounded border border-amber-400/20 bg-amber-400/10 px-2 py-0.5 font-mono text-[.65rem] uppercase text-amber-300">{t.auditNamingReconstructed}</span>}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{sourceLabel[r.source] || r.source}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${namingStatusClass[r.status] || ''}`}>{r.status === 'renamed' ? t.auditNamingRenamed : r.status === 'failed' ? t.auditNamingFailed : t.auditNamingSaveFailed}</span><div className="mt-1 font-mono text-xs text-text-muted">{r.save_ok == null ? '—' : r.save_ok ? `✓${r.save_code != null ? ` code ${r.save_code}` : ''}` : '✗'}</div>{r.status !== 'renamed' && r.error && <div className="mt-1 max-w-[240px] text-xs text-rose-200/80">{r.error}</div>}</td></tr>)}</tbody></table></div>
              {!namingLoading && !visibleNamingRows.length && <div className="p-10 text-center text-text-muted">{t.auditNamingNoRows}</div>}
            </div>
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
              <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#0A1622] font-mono text-[.65rem] uppercase tracking-wider text-text-muted"><tr><th className="px-4 py-3">ONU</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">PON</th><th className="px-4 py-3">Rx sekarang</th><th className="px-4 py-3">Slope</th><th className="px-4 py-3">Proyeksi tembus -27</th><th className="px-4 py-3">Risiko</th><th className="px-4 py-3">Data</th></tr></thead><tbody className="divide-y divide-white/[.04]">{predLoading && !predRows.length ? <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat watchlist…</td></tr> : visiblePredRows.map(r => <tr key={r.onu_id} className="hover:bg-white/[.02]"><td className="px-4 py-3 font-medium">{r.onu_name || '—'}</td><td className="px-4 py-3 font-medium">{r.olt_name}<div className="font-mono text-xs text-text-muted">{r.olt_ip}</div></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">PON {r.pon_label}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.current_rx == null ? '—' : `${r.current_rx.toFixed(2)} dBm`}</td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.slope_db_per_day == null ? '—' : `${r.slope_db_per_day > 0 ? '+' : ''}${r.slope_db_per_day.toFixed(2)} dB/hari`}</td><td className="px-4 py-3 text-xs">{r.current_rx != null && r.current_rx < -27 ? 'Sudah di bawah -27 dBm' : r.projected_cross_date ? <>{new Date(r.projected_cross_date).toLocaleDateString('id-ID')}<div className="font-mono text-xs text-text-muted">dalam {r.days_to_threshold != null ? r.days_to_threshold.toFixed(1) : '—'} hari, jika tren berlanjut</div></> : '—'}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${riskClass[r.risk_level] || ''}`}>{r.risk_level === 'high' ? 'Tinggi' : 'Medium'}</span></td><td className="whitespace-nowrap px-4 py-3 font-mono text-xs">{r.data_days} hari</td></tr>)}</tbody></table></div>
              {!predLoading && !visiblePredRows.length && <div className="p-10 text-center text-text-muted">Tidak ada ONU di watchlist Sinyal Melemah.</div>}
            </div>
          </>
        )}
      </div>
    </MainLayout>
  );
}
