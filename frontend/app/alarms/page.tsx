'use client';

import React, { useEffect, useState, useCallback } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import { useRouter } from 'next/navigation';
import { fetchAlarms, fetchAlarmSummary, fetchOLTList, acknowledgeAlarm, closeAlarm, resendAlarmToTelegram } from '@/lib/api';
import { cn, timeAgo, getBadgeClass, disconnectReasonLabel } from '@/lib/utils';
import type { Alarm, AlarmSummary } from '@/lib/mock-data';

const SEVERITY_FILTERS = ['all', 'critical', 'warning', 'info'] as const;
const STATUS_FILTERS = ['all', 'active', 'acknowledged', 'closed'] as const;

export default function AlarmsPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const { t } = useTranslation();
  const router = useRouter();
  const [alarms, setAlarms] = useState<Alarm[]>([]);
  // Blocker 5: ringkasan TANPA limit baris + daftar OLT LENGKAP — keduanya
  // dari endpoint yang benar, bukan dari 100 baris alarm terbaru.
  const [summary, setSummary] = useState<AlarmSummary>({ active: 0, critical: 0, unacked: 0, closed: 0, olt_names: [] });
  const [oltOptions, setOltOptions] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [severityFilter, setSeverityFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('active');
  const [oltFilter, setOltFilter] = useState<string>('all');
  const [telegramToast, setTelegramToast] = useState<string | null>(null);
  const [resendingId, setResendingId] = useState<string | null>(null);

  useEffect(() => { hydrate(); }, [hydrate]);

  const loadAlarms = useCallback(async () => {
    try {
      const data = await fetchAlarms({
        severity: severityFilter !== 'all' ? severityFilter : undefined,
        status: statusFilter !== 'all' ? statusFilter : undefined,
      });
      setAlarms(oltFilter === 'all' ? data : data.filter((a) => a.olt_name === oltFilter));
    } catch (error) {
      console.error('Failed to load alarms:', error);
    } finally {
      setLoading(false);
    }
  }, [severityFilter, statusFilter, oltFilter]);

  // Blocker 5 (4 Des 2026): ringkasan dihitung server-side oleh
  // `GET /api/alarms/summary` (COUNT(*) di DB, tanpa limit 100). Sebelumnya
  // dihitung dari `fetchAlarms({})` — backend default limit 100 — sehingga
  // halaman Alarm menulis "25 aktif" sementara Dashboard KPI menulis 221.
  // Definisi "alarm aktif" = status != closed (sama persis dengan KPI).
  // Filter OLT diambil dari daftar OLT lengkap (27), bukan dari 100 baris
  // alarm terbaru (sebelumnya hanya 15 OLT; Bulus Ayam Putih tidak ada).
  const loadSummary = useCallback(async () => {
    try {
      setSummary(await fetchAlarmSummary());
    } catch { /* ringkasan boleh kosong; tabel tetap jalan */ }
  }, []);

  const loadOltOptions = useCallback(async () => {
    try {
      const olts = await fetchOLTList();
      setOltOptions(olts.map((o) => o.name).sort((a, b) => a.localeCompare(b)));
    } catch { /* filter tetap jalan; opsi boleh kosong */ }
  }, []);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    loadAlarms();
    loadSummary();
    loadOltOptions();
  }, [isAuthenticated, hasHydrated, router, loadAlarms, loadSummary, loadOltOptions]);

  const handleAck = async (id: string) => {
    await acknowledgeAlarm(id);
    loadAlarms();
    loadSummary();
  };

  const handleClose = async (id: string) => {
    await closeAlarm(id);
    loadAlarms();
    loadSummary();
  };

  const handleSendTelegram = async (id: string) => {
    setResendingId(id);
    try {
      const res = await resendAlarmToTelegram(id);
      setTelegramToast(res.message);
      setTimeout(() => setTelegramToast(null), 4000);
    } catch {
      setTelegramToast('Gagal meneruskan alarm ke Telegram.');
      setTimeout(() => setTelegramToast(null), 4000);
    } finally {
      setResendingId(null);
    }
  };

  if (!hasHydrated) {
    return (
      <MainLayout>
        <div className="flex items-center justify-center h-full min-h-[60vh]">
          <div className="w-8 h-8 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
        </div>
      </MainLayout>
    );
  }
  if (!isAuthenticated) return null;

  return (
    <MainLayout>
      <div className="space-y-6">
        {/* Header */}
        <div>
          <h1 className="text-xl font-bold text-text-primary tracking-tight">{t.alarmsTitle}</h1>
          <p className="text-sm text-text-muted mt-0.5">{t.alarmsSubtitle}</p>
        </div>

        {/* Summary cards — AKTIF dulu, jadi yang butuh aksi langsung kelihatan. */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {([
            { label: 'Alarm Aktif', value: summary.active, color: '#F59E0B' },
            { label: 'SEV-1 Kritis', value: summary.critical, color: '#F43F5E' },
            { label: 'Belum di-ACK', value: summary.unacked, color: '#F43F5E' },
            { label: 'Selesai', value: summary.closed, color: '#4EDEA3' },
          ] as const).map((c) => (
            <div key={c.label} className="noc-card p-4">
              <div className="label-caps text-text-muted">{c.label}</div>
              <div className="mt-1 font-mono text-2xl font-bold tabular-nums" style={{ color: c.color }}>{c.value}</div>
            </div>
          ))}
        </div>

        {/* Filters */}
        <div className="flex flex-wrap gap-6">
          <div>
            <span className="label-caps block mb-2">{t.colSeverity}</span>
            <div className="flex gap-1.5">
              {SEVERITY_FILTERS.map((f) => (
                <button
                  key={f}
                  onClick={() => setSeverityFilter(f)}
                  className={cn(
                    'filter-chip',
                    severityFilter === f && 'filter-chip-active'
                  )}
                >
                  {f === 'all' ? t.tabAll : f === 'critical' ? 'SEV-1 (Kritis)' : f === 'warning' ? 'SEV-2 (Peringatan)' : 'SEV-3 (Info)'}
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="label-caps block mb-2">{t.colStatus}</span>
            <div className="flex gap-1.5">
              {STATUS_FILTERS.map((f) => (
                <button
                  key={f}
                  onClick={() => setStatusFilter(f)}
                  className={cn(
                    'filter-chip',
                    statusFilter === f && 'filter-chip-active'
                  )}
                >
                  {f === 'all' ? t.tabAll : f === 'active' ? t.tabActive : f === 'acknowledged' ? t.tabAcknowledged : t.tabClosed}
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="label-caps block mb-2">OLT</span>
            <select
              value={oltFilter}
              onChange={(e) => setOltFilter(e.target.value)}
              className="noc-select !w-auto min-w-44"
              aria-label="Filter berdasarkan OLT"
            >
              <option value="all">Semua OLT</option>
              {oltOptions.map((o) => (
                <option key={o} value={o}>{o}</option>
              ))}
            </select>
          </div>
        </div>

        {/* Telegram feedback toast */}
        {telegramToast && (
          <div className="flex items-center gap-2 rounded-lg bg-[#229ED9]/15 border border-[#229ED9]/30 px-4 py-3 text-xs font-mono text-white animate-fadeIn">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="#229ED9">
              <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
            </svg>
            <span className="text-[#229ED9] font-semibold">{telegramToast}</span>
          </div>
        )}

        {/* Alarms Table */}
        <div className="noc-card overflow-hidden">
          {loading ? (
            <div className="flex items-center justify-center py-12">
              <div className="w-6 h-6 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
            </div>
          ) : alarms.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-12">
              <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#64748B" strokeWidth="1.5">
                <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
              </svg>
              <span className="label-caps mt-3 text-text-muted">{t.noActiveAlarms}</span>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="noc-table">
                <thead>
                  <tr>
                    <th>{t.colSeverity}</th>
                    <th>{t.colAlarmType}</th>
                    <th>OLT</th>
                    <th>PON</th>
                    <th>ONU</th>
                    <th>Rx Power</th>
                    <th>{t.colStatus}</th>
                    <th>{t.colCreatedAt}</th>
                    <th>{t.colAction}</th>
                  </tr>
                </thead>
                <tbody>
                  {alarms.map((alarm) => (
                    <tr
                      key={alarm.id}
                      className={cn(
                        alarm.severity === 'critical' && alarm.status === 'active' && 'border-l-2 border-noc-rose bg-noc-rose/[0.02]'
                      )}
                    >
                      <td>
                        <span className={cn(getBadgeClass(alarm.severity))}>
                          {alarm.severity === 'critical' ? 'SEV-1' : alarm.severity === 'warning' ? 'SEV-2' : 'SEV-3'}
                        </span>
                      </td>
                      <td>
                        <div className="flex items-center gap-1.5">
                          <span className={cn(
                            'px-1.5 py-0.5 rounded text-[0.6rem] font-semibold uppercase font-mono',
                            alarm.type === 'los' || alarm.type === 'olt_unreachable' ? 'bg-noc-rose/10 text-noc-rose' : 'bg-noc-amber/10 text-noc-amber'
                          )}>
                            {alarm.type.replace(/_/g, ' ')}
                          </span>
                          {alarm.type === 'los' && alarm.disconnect_reason && (
                            <span
                              className="px-1.5 py-0.5 rounded text-[0.6rem] font-semibold font-mono bg-noc-cyan/10 text-noc-cyan border border-noc-cyan/30"
                              title={alarm.disconnect_reason === 'dying_gasp' ? 'ONU sempat kirim sinyal mati (listrik pelanggan padam)' : alarm.disconnect_reason === 'laser_out' ? 'Sinyal hilang (kabel putus / redaman)' : undefined}
                            >
                              {disconnectReasonLabel(alarm.disconnect_reason)}
                            </span>
                          )}
                          {alarm.sent_to_telegram && (
                            <span
                              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[0.55rem] font-mono font-medium bg-[#229ED9]/15 text-[#229ED9] border border-[#229ED9]/30"
                              title={t.telegramSentBadge}
                            >
                              <svg width="8" height="8" viewBox="0 0 24 24" fill="currentColor">
                                <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
                              </svg>
                              <span>TG</span>
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="text-noc-cyan font-mono">{alarm.olt_name}</td>
                      <td className="text-text-secondary font-mono">{alarm.pon_label || '—'}</td>
                      <td className="max-w-[220px] break-words whitespace-normal text-text-secondary font-mono text-[0.7rem]">{alarm.onu_name || alarm.onu_serial || '—'}{alarm.onu_name && alarm.onu_serial ? <div className="break-all text-[0.58rem] text-text-muted">{alarm.onu_serial}</div> : null}</td>
                      <td>
                        {alarm.rx_power !== null ? (
                          <span className={cn(
                            'font-semibold font-mono',
                            alarm.rx_power < -30 ? 'text-noc-red-deep' :
                            alarm.rx_power < -27 ? 'text-noc-rose' :
                            alarm.rx_power < -25 ? 'text-noc-amber' : 'text-noc-emerald'
                          )}>
                            {alarm.rx_power.toFixed(1)} dBm
                          </span>
                        ) : (
                          <span className="text-text-muted font-mono">—</span>
                        )}
                      </td>
                      <td>
                        <span className={cn(getBadgeClass(alarm.status))}>
                          {alarm.status === 'active' ? t.tabActive : alarm.status === 'acknowledged' ? t.tabAcknowledged : t.tabClosed}
                        </span>
                      </td>
                      <td className="text-text-muted font-mono text-xs">{timeAgo(alarm.created_at)}</td>
                      <td>
                        <div className="flex items-center gap-1.5">
                          {alarm.status === 'active' && (
                            <button
                              onClick={() => handleAck(alarm.id)}
                              className="btn-secondary !h-6 !text-[0.65rem] !px-2.5 font-mono"
                            >
                              {t.btnAck}
                            </button>
                          )}
                          {alarm.status === 'acknowledged' && (
                            <button
                              onClick={() => handleClose(alarm.id)}
                              className="btn-primary !h-6 !text-[0.65rem] !px-2.5 font-mono"
                            >
                              {t.btnClose}
                            </button>
                          )}
                          {/* Send / Resend to Telegram Button */}
                          <button
                            onClick={() => handleSendTelegram(alarm.id)}
                            disabled={resendingId === alarm.id}
                            className="btn-ghost !h-6 !px-2 !text-[#229ED9] border border-[#229ED9]/25 hover:bg-[#229ED9]/15 flex items-center gap-1"
                            title={t.telegramResendBtn}
                          >
                            <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor">
                              <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
                            </svg>
                            <span className="text-[0.6rem] font-mono hidden sm:inline">TG</span>
                          </button>
                          {alarm.status === 'closed' && (
                            <span className="font-mono text-[0.6rem] text-text-muted">—</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </MainLayout>
  );
}
