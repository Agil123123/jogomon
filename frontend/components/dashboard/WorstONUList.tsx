'use client';

// ============================================================
// JOGO-MON — Worst ONU List (Gemini redesign)
// Tabel "ONU Sinyal Terlemah": top 6 ONU dengan Rx terendah, data asli.
// Format Rx 1 desimal (ala Gemini, mis. -29,8 dBm). Tx hanya ditampilkan
// kalau terukur — tidak ada angka karangan.
// ============================================================

import React from 'react';
import { useTranslation } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import type { WorstONU } from '@/lib/mock-data';

interface Props {
  data: WorstONU[];
}

/** 1 desimal dengan koma (ID), mis. -29,8 — format yang dipakai Gemini. */
function fmtDbm1(v: number): string {
  return `${v.toFixed(1).replace('.', ',')} dBm`;
}

export function WorstONUList({ data }: Props) {
  const { t } = useTranslation();
  const rows = data.slice(0, 6);

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 border-l-4 border-l-amber-500 bg-white shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-2 px-4 pt-4">
        <h3 className="flex items-center gap-2 text-sm font-bold text-navy-800">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-amber-50 text-amber-600" aria-hidden="true">
            <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.55a11 11 0 0 1 14.08 0" /><path d="M1.42 9a16 16 0 0 1 21.16 0" /><path d="M8.53 16.11a6 6 0 0 1 6.95 0" /><line x1="12" y1="20" x2="12.01" y2="20" /></svg>
          </span>
          {t.worstOnuTitle}
        </h3>
        <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[0.6875rem] font-semibold text-amber-700">
          {t.weakOnuThreshold}
        </span>
      </div>

      <div className="mt-3 flex-1 overflow-x-auto px-2 pb-2">
        {rows.length === 0 ? (
          <p className="px-2 py-8 text-center text-sm text-slate-500">{t.worstOnuSubtitle}</p>
        ) : (
          <table className="noc-table w-full text-sm">
            <thead>
              <tr>
                <th className="w-8">#</th>
                <th>{t.weakOnuColId}</th>
                <th>{t.colLocation}</th>
                <th className="w-24 text-right">{t.colRxPower}</th>
                <th className="w-24 text-right">{t.colTxPower}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((onu, idx) => {
                const isCritical = onu.rx_power <= -27;
                return (
                  <tr key={onu.id}>
                    <td className="font-mono text-xs text-slate-400 tabular-nums">{idx + 1}</td>
                    <td className="whitespace-nowrap">
                      <span className="flex items-center gap-1.5">
                        <span
                          aria-hidden="true"
                          className={cn('h-2 w-2 flex-shrink-0 rounded-full', onu.status === 'online' ? 'bg-emerald-500' : 'bg-rose-500')}
                          title={onu.status}
                        />
                        <span className="block font-semibold text-slate-900">{onu.name || onu.serial_number}</span>
                      </span>
                      {onu.name && (
                        <span className="block font-mono text-xs text-slate-500">{onu.serial_number}</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap">
                      <span className="block font-medium text-slate-900">{onu.olt_name}</span>
                      <span className="block font-mono text-xs text-slate-500">PON {onu.pon_label}</span>
                    </td>
                    <td className="text-right">
                      <span className={cn(
                        'inline-flex rounded-full border px-2 py-0.5 font-mono text-xs font-bold tabular-nums',
                        isCritical ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-amber-200 bg-amber-50 text-amber-700',
                      )}>
                        {fmtDbm1(onu.rx_power)}
                      </span>
                    </td>
                    <td className="whitespace-nowrap text-right font-mono text-xs text-slate-600 tabular-nums">
                      {onu.tx_power != null ? fmtDbm1(onu.tx_power) : '—'}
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
