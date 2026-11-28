'use client';

import React from 'react';

/** Alerts column: ONU-online ring gauge + SEV-1 shield.
 *  All numbers come from live props — nothing is mocked here.
 *  Counts are the KPI backend counts (status != closed), NOT the
 *  100-row alarm list — that mismatch is what made the shield show
 *  "4 aktif / 0 SEV-1" while the KPI said 147 / 113 (fix1). */
interface Props {
  onlineOnu: number;
  totalOnu: number;
  /** ONU yang Rx-nya terukur (donut optik) — subset dari total terdaftar. */
  measuredOnu: number;
  sev1Count: number;
  activeAlarms: number;
  unackedCount: number;
}

export function AlertsShield({ onlineOnu, totalOnu, measuredOnu, sev1Count, activeAlarms, unackedCount }: Props) {
  const pct = totalOnu > 0 ? (onlineOnu / totalOnu) * 100 : 0;
  const r = 52;
  const circ = 2 * Math.PI * r;
  const dash = (pct / 100) * circ;
  const hasSev1 = sev1Count > 0;

  return (
    <div className="chart-card flex flex-col gap-4 p-4">
      <div>
        <h3 className="section-title">Alerts</h3>
        <p className="section-subtitle">ONU online &amp; alarm kritis aktif</p>
      </div>

      {/* Ring gauge */}
      <div className="flex flex-1 items-center gap-4">
        <div className="relative h-28 w-28 flex-shrink-0">
          <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90" aria-hidden="true">
            <circle cx="60" cy="60" r={r} fill="none" stroke="rgba(148,163,184,0.12)" strokeWidth="10" />
            <circle cx="60" cy="60" r={r} fill="none" stroke={pct >= 90 ? 'var(--color-noc-emerald)' : pct >= 75 ? 'var(--color-noc-amber)' : 'var(--color-noc-rose)'} strokeWidth="10" strokeLinecap="round" strokeDasharray={`${dash} ${circ}`} />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="font-mono text-xl font-bold text-text-primary tabular-nums">{pct.toFixed(0)}%</span>
            <span className="label-caps text-[0.55rem]">ONU Online</span>
          </div>
        </div>
        <div className="min-w-0 flex-1 space-y-1.5 font-mono text-xs">
          <div className="flex justify-between gap-2"><span className="text-text-muted">Online</span><span className="font-bold text-noc-emerald tabular-nums">{onlineOnu}</span></div>
          <div className="flex justify-between gap-2"><span className="text-text-muted">Total terdaftar</span><span className="font-bold text-text-primary tabular-nums">{totalOnu}</span></div>
          <div className="flex justify-between gap-2"><span className="text-text-muted">Terukur Rx</span><span className="font-bold text-text-primary tabular-nums">{measuredOnu}</span></div>
          <div className="flex justify-between gap-2"><span className="text-text-muted">Alarm aktif</span><span className="font-bold text-noc-amber tabular-nums">{activeAlarms}</span></div>
          <div className="flex justify-between gap-2"><span className="text-text-muted">Belum di-ACK</span><span className="font-bold text-noc-rose tabular-nums">{unackedCount}</span></div>
        </div>
      </div>

      {/* SEV-1 shield — caption + warna mengikuti hitungan nyata (fix1):
          jangan klaim "butuh aksi sekarang" kalau SEV-1 = 0. */}
      <div className={`flex items-center gap-3 rounded-2xl border p-3 ${hasSev1 ? 'border-noc-rose/40 bg-noc-rose/[0.08]' : 'border-noc-emerald/40 bg-noc-emerald/[0.06]'}`}>
        <svg width="40" height="44" viewBox="0 0 24 26" fill="none" aria-hidden="true">
          <path d="M12 1 L22 5 V13 C22 19 17.5 23.5 12 25 C6.5 23.5 2 19 2 13 V5 Z" stroke={hasSev1 ? 'var(--color-noc-rose)' : 'var(--color-noc-emerald)'} strokeWidth="1.6" fill={hasSev1 ? 'rgba(244,63,94,0.12)' : 'rgba(78,222,163,0.10)'} />
          <path d="M12 7 V13" stroke={hasSev1 ? 'var(--color-noc-rose)' : 'var(--color-noc-emerald)'} strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="12" cy="17" r="1.1" fill={hasSev1 ? 'var(--color-noc-rose)' : 'var(--color-noc-emerald)'} />
        </svg>
        <div className="min-w-0">
          <div className="flex items-baseline gap-2">
            <span className={`font-mono text-3xl font-bold tabular-nums ${hasSev1 ? 'text-noc-rose' : 'text-noc-emerald'}`}>{sev1Count}</span>
            <span className={`label-caps ${hasSev1 ? 'text-noc-rose' : 'text-noc-emerald'}`}>SEV-1 Kritis</span>
          </div>
          <p className="mt-0.5 text-[0.7rem] text-text-secondary">
            {hasSev1 ? 'Alarm kritis aktif — butuh aksi NOC sekarang.' : 'Tidak ada alarm SEV-1 aktif saat ini.'}
          </p>
        </div>
      </div>
    </div>
  );
}
