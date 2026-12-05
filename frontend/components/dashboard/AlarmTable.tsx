'use client';

// ============================================================
// JOGO-MON — Alarm Table (Gemini redesign, BARU)
// Tabel "Yang Bermasalah Sekarang": alarm aktif terbaru (top 7) dengan
// filter severity dan tombol Ack yang memanggil API asli
// (acknowledgeAlarm), bukan toggle lokal. Semua data dari API asli.
// ============================================================

import React, { useMemo, useState } from 'react';
import { useTranslation } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import type { Alarm } from '@/lib/mock-data';

type SeverityFilter = 'all' | 'critical' | 'warning';

interface Props {
  /** Alarm aktif (sudah difilter active_only oleh page). */
  alarms: Alarm[];
  /** Dipanggil saat tombol "Tandai" diklik — harus memanggil API ack. */
  onAck: (alarmId: string) => void;
  /** ID alarm yang sedang di-ack (tombol di-disable selama request). */
  ackBusyId?: string | null;
}

const SEVERITY_BADGE: Record<'critical' | 'warning' | 'info', string> = {
  critical: 'border-rose-200 bg-rose-50 text-rose-700',
  warning: 'border-amber-200 bg-amber-50 text-amber-700',
  info: 'border-slate-200 bg-slate-50 text-slate-600',
};

function formatTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function AlarmTable({ alarms, onAck, ackBusyId }: Props) {
  const { t } = useTranslation();
  const [severity, setSeverity] = useState<SeverityFilter>('all');

  const rows = useMemo(() => {
    const filtered = severity === 'all' ? alarms : alarms.filter((a) => a.severity === severity);
    return [...filtered]
      .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
      .slice(0, 7);
  }, [alarms, severity]);

  const critCount = alarms.filter((a) => a.severity === 'critical').length;

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 border-l-4 border-l-rose-500 bg-white shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-2 px-4 pt-4">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-bold text-navy-800">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-rose-50 text-rose-600" aria-hidden="true">
              <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" /><line x1="12" y1="9" x2="12" y2="13" /><line x1="12" y1="17" x2="12.01" y2="17" /></svg>
            </span>
            {t.alarmPriorityTitle} — {t.alarmTableTitle}
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            {alarms.length} {t.kpiActiveAlarms.toLowerCase()}
            {critCount > 0 && (
              <span className="ml-2 font-semibold text-rose-600">• {critCount} {t.critical.toLowerCase()}</span>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t.colSeverity}>
          {(['all', 'critical', 'warning'] as SeverityFilter[]).map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setSeverity(s)}
              aria-pressed={severity === s}
              className={cn(
                'rounded-full px-2.5 py-1 text-xs font-semibold transition-colors',
                severity === s
                  ? 'bg-navy-800 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200',
              )}
            >
              {s === 'all' ? t.tabAll : s === 'critical' ? t.critical : t.warning}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 flex-1 overflow-x-auto px-2 pb-2">
        {rows.length === 0 ? (
          <p className="px-2 py-8 text-center text-sm text-slate-500">{t.noActiveAlarms}</p>
        ) : (
          <table className="noc-table w-full text-sm">
            <thead>
              <tr>
                <th className="w-20">{t.alarmColTime}</th>
                <th className="w-24">{t.colSeverity}</th>
                <th>{t.alarmColOltPon}</th>
                <th>{t.alarmColDevice}</th>
                <th>{t.alarmColMessage}</th>
                <th className="w-28 text-right">{t.colStatus}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((a) => {
                const acked = a.status === 'acknowledged';
                const busy = ackBusyId === a.id;
                return (
                  <tr key={a.id}>
                    <td className="whitespace-nowrap font-mono text-xs text-slate-500 tabular-nums">
                      {formatTime(a.created_at)}
                    </td>
                    <td>
                      <span className={cn('inline-flex rounded-full border px-2 py-0.5 text-[0.6875rem] font-semibold', SEVERITY_BADGE[a.severity])}>
                        {a.severity === 'critical' ? t.critical : a.severity === 'warning' ? t.warning : a.severity}
                      </span>
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="block font-semibold text-slate-900">{a.olt_name}</span>
                      {a.pon_label && <span className="block font-mono text-xs text-slate-500">PON {a.pon_label}</span>}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="block font-mono text-xs text-slate-900">{a.onu_name || a.onu_serial || '—'}</span>
                      {a.rx_power !== null && a.rx_power !== undefined && (
                        <span className="block font-mono text-xs text-slate-500">Rx {a.rx_power.toFixed(1)} dBm</span>
                      )}
                    </td>
                    <td className="min-w-40 max-w-xs">
                      <span className="block text-xs leading-snug text-slate-600 line-clamp-2">{a.message}</span>
                    </td>
                    <td className="text-right">
                      {acked ? (
                        <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-1 text-[0.6875rem] font-semibold text-emerald-700">
                          <span aria-hidden="true">✓</span> {t.tabAcknowledged}
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => onAck(a.id)}
                          disabled={busy}
                          className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 shadow-sm transition-colors hover:border-navy-800 hover:text-navy-800 disabled:cursor-wait disabled:opacity-50"
                        >
                          {busy ? '…' : t.alarmAckMark}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
