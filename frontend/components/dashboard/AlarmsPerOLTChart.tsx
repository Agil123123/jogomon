'use client';

// ============================================================
// JOGO-MON — Alarms per OLT (Gemini redesign)
// List top 5 OLT dengan alarm aktif terbanyak, badge "N Kritis" (rose)
// + "N Total" (amber) ala Gemini. Jumlah kritis dihitung dari daftar
// alarm aktif (severity critical, status bukan closed).
// ============================================================

import React from 'react';
import Link from 'next/link';
import { useTranslation } from '@/lib/i18n';
import type { Alarm, OLTSummary } from '@/lib/mock-data';

interface Props {
  data: OLTSummary[];
  /** Daftar alarm aktif (untuk hitung kritis per OLT). */
  alarms?: Alarm[];
}

export function AlarmsPerOLTChart({ data, alarms }: Props) {
  const { t } = useTranslation();

  const critByOlt = new Map<string, number>();
  if (alarms) {
    for (const a of alarms) {
      if (a.severity === 'critical' && a.status !== 'closed' && a.olt_id) {
        critByOlt.set(a.olt_id, (critByOlt.get(a.olt_id) ?? 0) + 1);
      }
    }
  }

  const rows = [...data]
    .filter((o) => o.active_alarms > 0)
    .sort((a, b) => b.active_alarms - a.active_alarms)
    .slice(0, 5);
  const total = data.reduce((a, o) => a + o.active_alarms, 0);

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-navy-800">{t.alarmPerOltTitle}</h3>
          <p className="mt-0.5 text-xs text-slate-500">{t.alarmPerOltSubtitle}</p>
        </div>
        <span className="rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 font-mono text-[0.6875rem] font-semibold text-rose-700 tabular-nums">
          {total} {t.active}
        </span>
      </div>

      <div className="mt-4 flex flex-1 flex-col justify-between gap-3">
        {rows.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">{t.alarmPerOltEmpty}</p>
        ) : (
          rows.map((olt) => {
            const crit = critByOlt.get(olt.id) ?? 0;
            return (
              <div key={olt.id} className="flex items-center justify-between gap-2 border-b border-slate-100 pb-3 last:border-b-0 last:pb-0">
                <div className="min-w-0">
                  <Link
                    href={`/olt/${olt.id}`}
                    title={olt.name}
                    className="block truncate text-sm font-bold text-navy-800 hover:underline"
                  >
                    {olt.name}
                  </Link>
                  <span className="block truncate font-mono text-[0.65rem] text-slate-500">
                    {olt.group} • {olt.vendor}
                  </span>
                </div>
                <div className="flex flex-shrink-0 items-center gap-1.5">
                  {crit > 0 && (
                    <span className="rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 font-mono text-[0.6875rem] font-bold text-rose-700 tabular-nums">
                      {crit} {t.critical}
                    </span>
                  )}
                  <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 font-mono text-[0.6875rem] font-bold text-amber-700 tabular-nums">
                    {olt.active_alarms} {t.colAlarms}
                  </span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
