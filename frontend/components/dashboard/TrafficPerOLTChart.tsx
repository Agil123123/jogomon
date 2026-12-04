'use client';

import React from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import type { OLTSummary } from '@/lib/mock-data';

/** Traffic per OLT — horizontal lollipop-style bars, Down cyan / Up pale.
 *  Green is NOT used for traffic (green = normal status only). */
/** Short display name for the Y axis — the full OLT name never fits in
 *  175-190px and Recharts was mangling it mid-word ("OLT DIST JLPEMU",
 *  "OLT DISTSRATEN-..."). Full name stays in the tooltip + title (fix1).
 *  Polish #8 (sisa): singkatan commit 76ec90c masih kepanjangan —
 *  "BULUS ARAH AYAM…" kehilangan "PUTIH" (ciri pembeda), dan nama DB
 *  Ngawen punya SPASI DI DEPAN (" OLT-DIST-...") sehingga strip prefix
 *  "^OLT" gagal → "OLT-DIST-NGAWEN-JON…". Perbaikan:
 *  1. trim() dulu, lalu buang prefix "OLT" + "DIST"/"POP" (spasi/hyphen);
 *  2. buang kata area di depan (BULUS/MIRIT/ARAH/POP/TO/JL) selama masih
 *     ada token lain — yang tersisa adalah nama khasnya ("AYAM PUTIH");
 *  3. buang prefix hyphen ("POP-DANGURAN" -> "DANGURAN");
 *  4. cap 26 karakter dengan potong di batas kata + "…" (safety net).
 *  Hasil: semua 27 OLT unik, terpanjang 25 karakter ("NGAWEN-...-KWAREN",
 *  "SRATEN-...-NGINGAS") — muat di YAxis 190px. */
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
      // Tabrakan: pakai nama lengkap tanpa prefix (masih muat di YAxis 190px
      // untuk nama ~25 karakter; tooltip tetap menampilkan nama penuh).
      out.set(names[i], names[i].trim().replace(/^OLT(?:[ -](?:DIST|POP))?[ -]?/i, '').trim());
    }
  }
  return out;
}

/** Format tick sumbu-X (Gbps) — polish #8: format lama membulatkan ke
 *  1 desimal sehingga tick berbeda jadi label sama ("0,1 G" dua kali).
 *  2 desimal + buang nol akhir: 0.05 -> "0,05", 0.1 -> "0,1", 1 -> "1". */
export function formatGbpsTick(v: number): string {
  const s = v.toFixed(2).replace(/\.?0+$/, '');
  return s.replace('.', ',');
}

export function TrafficPerOLTChart({ data }: { data: OLTSummary[] }) {
  const uniq = uniqueShortNames(data.map((o) => o.name));
  const rows = [...data]
    .map((o) => ({
      name: uniq.get(o.name) ?? shortOltName(o.name),
      fullName: o.name,
      down: parseFloat((o.traffic_in_mbps / 1000).toFixed(2)),
      up: parseFloat((o.traffic_out_mbps / 1000).toFixed(2)),
      total: o.traffic_in_mbps + o.traffic_out_mbps,
    }))
    .sort((a, b) => b.total - a.total);

  return (
    <div className="chart-card flex flex-col p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="section-title">Trafik per OLT</h3>
          <p className="section-subtitle">Down / Up per perangkat (Gbps)</p>
        </div>
        <div className="flex gap-1.5">
          <span className="chart-chip" style={{ color: 'var(--color-noc-cyan)' }}>↓ Down</span>
          <span className="chart-chip" style={{ color: 'var(--color-noc-cyan-soft)' }}>↑ Up</span>
        </div>
      </div>
      <div className="chart-plot mt-3 flex-1" style={{ minHeight: Math.max(320, rows.length * 16) }}>
        <div className="relative z-10 h-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows} layout="vertical" margin={{ top: 8, right: 32, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="2 6" stroke="rgba(148,163,184,0.16)" horizontal={false} />
              <XAxis type="number" tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} unit=" G" tickFormatter={formatGbpsTick} />
              <YAxis type="category" dataKey="name" width={190} interval={0} tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} />
              <Tooltip
                contentStyle={{ background: 'var(--color-surface-1)', border: '1px solid rgba(87,172,191,0.35)', borderRadius: '0.5rem', backdropFilter: 'blur(10px)' }}
                labelStyle={{ color: 'var(--color-noc-cyan)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }}
                itemStyle={{ color: 'var(--color-text-primary)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.75rem' }}
                labelFormatter={(label, payload) => (payload?.[0]?.payload?.fullName as string) || label}
                formatter={(v, name) => [`${Number(v).toFixed(2)} Gbps`, name === 'down' ? 'Down' : 'Up'] as [string, string]}
              />
              <Bar dataKey="down" fill="var(--color-noc-cyan)" fillOpacity={0.95} barSize={10} radius={[0, 4, 4, 0]} />
              <Bar dataKey="up" fill="var(--color-noc-cyan-soft)" fillOpacity={0.9} barSize={10} radius={[0, 4, 4, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
