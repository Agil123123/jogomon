'use client';

// ============================================================
// JOGO-MON — Traffic per OLT (Gemini redesign)
// List top 5 OLT berdasarkan total trafik (Down + Up), progress bar
// navy ala Gemini. Dulu bar chart Recharts semua OLT.
// ============================================================

import React from 'react';
import Link from 'next/link';
import { useTranslation } from '@/lib/i18n';
import type { OLTSummary } from '@/lib/mock-data';

/** Short display name — nama OLT penuh tidak muat di baris list.
 *  trim() dulu, lalu buang prefix "OLT" + "DIST"/"POP"; buang kata area
 *  di depan (BULUS/MIRIT/ARAH/POP/TO/JL) selama masih ada token lain;
 *  cap 26 karakter dengan potong di batas kata + "…" (safety net). */
const OLT_AREA_STOP_WORDS = new Set(['BULUS', 'MIRIT', 'ARAH', 'POP', 'TO', 'JL']);

function shortOltName(name: string): string {
  let s = name.trim().replace(/^OLT(?:[ -](?:DIST|POP))?[ -]?/i, '').trim();
  s = s.replace(/^(?:DIST|POP)-/i, '');
  const parts = s.split(/\s+/);
  while (parts.length > 1 && OLT_AREA_STOP_WORDS.has(parts[0].toUpperCase())) {
    parts.shift();
  }
  s = parts.join(' ');
  if (s.length <= 26) return s;
  const cut = s.lastIndexOf(' ', 26);
  const head = (cut > 8 ? s.slice(0, cut) : s.slice(0, 25)).trim();
  return `${head}…`;
}

/** Buat nama pendek yang dijamin unik: tabrakan dipanjangkan sampai penuh. */
export function uniqueShortNames(names: string[]): Map<string, string> {
  const shorts = names.map(shortOltName);
  const counts = new Map<string, number>();
  for (const s of shorts) counts.set(s, (counts.get(s) ?? 0) + 1);
  const out = new Map<string, string>();
  for (let i = 0; i < names.length; i++) {
    if ((counts.get(shorts[i]) ?? 0) <= 1) {
      out.set(names[i], shorts[i]);
    } else {
      out.set(names[i], names[i].trim().replace(/^OLT(?:[ -](?:DIST|POP))?[ -]?/i, '').trim());
    }
  }
  return out;
}

/** Format Gbps 2 desimal dengan koma (ID), mis. 1,28. */
function fmtGbps(v: number): string {
  return v.toFixed(2).replace('.', ',');
}

export function TrafficPerOLTChart({ data }: { data: OLTSummary[] }) {
  const { t } = useTranslation();
  const uniq = uniqueShortNames(data.map((o) => o.name));
  const rows = [...data]
    .map((o) => ({
      id: o.id,
      name: uniq.get(o.name) ?? shortOltName(o.name),
      fullName: o.name,
      vendor: o.vendor,
      downGbps: o.traffic_in_mbps / 1000,
      upMbps: o.traffic_out_mbps,
      total: o.traffic_in_mbps + o.traffic_out_mbps,
    }))
    .sort((a, b) => b.total - a.total)
    .slice(0, 5);
  const maxTotal = rows.length > 0 ? rows[0].total : 0;

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div>
        <h3 className="text-sm font-bold text-navy-800">{t.trafficPerOltTitle}</h3>
        <p className="mt-0.5 text-xs text-slate-500">{t.trafficPerOltSubtitle}</p>
      </div>

      <div className="mt-4 flex flex-1 flex-col justify-between gap-4">
        {rows.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">{t.oltNoMatch}</p>
        ) : (
          rows.map((r) => {
            const pct = maxTotal > 0 ? Math.round((r.total / maxTotal) * 100) : 0;
            return (
              <div key={r.id}>
                <div className="flex items-baseline justify-between gap-2">
                  <Link
                    href={`/olt/${r.id}`}
                    title={r.fullName}
                    className="min-w-0 truncate text-sm font-bold text-navy-800 hover:underline"
                  >
                    {r.name}
                    <span className="ml-1.5 font-mono text-[0.65rem] font-normal text-slate-400">{r.vendor}</span>
                  </Link>
                  <span className="flex-shrink-0 font-mono text-xs text-slate-600 tabular-nums">
                    <span className="font-bold text-navy-800">{fmtGbps(r.downGbps)} Gbps</span>
                    {' / '}
                    <span>{r.upMbps.toFixed(0).replace('.', ',')} Mbps</span>
                  </span>
                </div>
                <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full rounded-full bg-navy-800" style={{ width: `${pct}%` }} />
                </div>
                <div className="mt-1 flex justify-between font-mono text-[0.65rem] text-slate-400">
                  <span>↓ {t.trafficDownload} {fmtGbps(r.downGbps)} Gbps</span>
                  <span>↑ {t.trafficUpload} {r.upMbps.toFixed(0)} Mbps</span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
