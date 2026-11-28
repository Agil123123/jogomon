'use client';

import React from 'react';
import type { OLTSummary } from '@/lib/mock-data';

/** Alarm per OLT — simple horizontal bars from live OLT data. */
export function AlarmsPerOLTChart({ data }: { data: OLTSummary[] }) {
  const rows = [...data].sort((a, b) => b.active_alarms - a.active_alarms);
  const max = Math.max(1, ...rows.map((o) => o.active_alarms));
  const total = rows.reduce((a, o) => a + o.active_alarms, 0);

  return (
    <div className="chart-card flex min-h-0 flex-col p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="section-title">Alarm per OLT</h3>
          <p className="section-subtitle">Alarm aktif per perangkat</p>
        </div>
        <span className="chart-chip" style={{ color: 'var(--color-noc-rose)' }}>{total} aktif</span>
      </div>
      {/* List TINGGI TETAP 282px (~8 baris) + scroll internal, dipasangkan
          dengan histogram Sebaran Daya (~344px): 282 = 344 - header/padding
          ~84px. max-h membatasi kontribusi max-content ke grid row. */}
      <ul className="mt-3 max-h-[282px] min-h-0 flex-1 space-y-2.5 overflow-y-auto">
        {rows.map((olt) => (
          <li key={olt.id}>
            <div className="mb-1 flex items-center justify-between gap-2 font-mono text-[0.68rem]">
              <span className="truncate text-text-secondary">{olt.name}</span>
              <span className="font-bold text-text-primary tabular-nums">{olt.active_alarms}</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
              <div
                className="h-full rounded-full"
                style={{
                  width: `${(olt.active_alarms / max) * 100}%`,
                  background: olt.active_alarms > 0 ? 'var(--color-noc-rose)' : 'rgba(148,163,184,0.25)',
                }}
              />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
