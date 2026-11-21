'use client';

import { useState, useEffect, useCallback } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import { fetchPollingAudit, type PollingLog } from '@/lib/api';
import { useRouter } from 'next/navigation';

const statusClass: Record<string, string> = {
  success: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20',
  partial: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
  failed: 'text-rose-300 bg-rose-400/10 border-rose-400/20',
};

export default function AuditPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const router = useRouter();
  const [rows, setRows] = useState<PollingLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [protocol, setProtocol] = useState('all');
  const [status, setStatus] = useState('all');
  const [query, setQuery] = useState('');
  const [oltFilter, setOltFilter] = useState('all');
  const [error, setError] = useState<string | null>(null);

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
  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    load();
    const timer = window.setInterval(load, 30000);
    return () => window.clearInterval(timer);
  }, [hasHydrated, isAuthenticated, router, load]);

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
  return (
    <MainLayout>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div><h1 className="page-title">Audit Polling</h1><p className="page-subtitle">Riwayat koneksi SSH dan SNMP setiap OLT</p></div>
          <button onClick={load} className="rounded-md border border-white/10 bg-white/[.04] px-4 py-2 font-mono text-xs uppercase tracking-wider text-text-secondary hover:text-text-primary">Refresh</button>
        </div>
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
          <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead className="sticky top-0 z-10 border-b border-white/[.06] bg-[#020202]/90 font-mono text-[.65rem] uppercase tracking-wider text-text-muted backdrop-blur"><tr><th className="px-4 py-3">Waktu</th><th className="px-4 py-3">OLT</th><th className="px-4 py-3">IP</th><th className="px-4 py-3">Protokol</th><th className="px-4 py-3">Status</th><th className="px-4 py-3">Durasi</th><th className="px-4 py-3">ONU</th><th className="px-4 py-3">Error</th></tr></thead><tbody className="divide-y divide-white/[.04]">{loading && !rows.length ? <tr><td colSpan={8} className="px-4 py-10 text-center text-text-muted">Memuat audit log…</td></tr> : visibleRows.map(r => <tr key={r.id} className="hover:bg-white/[.02]"><td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-text-secondary">{new Date(r.created_at).toLocaleString('id-ID')}</td><td className="px-4 py-3 font-medium">{r.olt_name}</td><td className="px-4 py-3 font-mono text-xs text-text-secondary">{r.ip_address}</td><td className="px-4 py-3 font-mono uppercase text-xs">{r.protocol}</td><td className="px-4 py-3"><span className={`rounded border px-2 py-1 font-mono text-[.65rem] uppercase ${statusClass[r.status] || ''}`}>{r.status}</span></td><td className="px-4 py-3 font-mono text-xs">{r.duration == null ? '—' : `${r.duration.toFixed(2)}s`}</td><td className="px-4 py-3 font-mono text-xs">{r.onu_count ?? '—'}</td><td className="max-w-[340px] px-4 py-3 text-xs text-rose-200/80">{r.error_msg || '—'}</td></tr>)}</tbody></table></div>
          {!loading && !visibleRows.length && <div className="p-10 text-center text-text-muted">Belum ada polling log yang cocok.</div>}
        </div>
      </div>
    </MainLayout>
  );
}
