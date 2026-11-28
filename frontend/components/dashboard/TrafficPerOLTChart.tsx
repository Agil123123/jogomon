'use client';

import React from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import type { OLTSummary } from '@/lib/mock-data';

/** Traffic per OLT — horizontal lollipop-style bars, Down cyan / Up pale.
 *  Green is NOT used for traffic (green = normal status only). */
/** Short display name for the Y axis — the full OLT name never fits in
 *  150-170px and Recharts was mangling it mid-word ("OLT DIST JLPEMU",
 *  "OLT DISTSRATEN-..."). Full name stays in the tooltip + title (fix1). */
function shortOltName(name: string): string {
  let s = name.replace(/^OLT[ -]?DIST[ -]?/i, '').replace(/^OLT[ -]?/i, '').trim();
  if (s.length <= 20) return s;
  const cut = s.lastIndexOf(' ', 20);
  const head = (cut > 8 ? s.slice(0, cut) : s.slice(0, 19)).trim();
  return `${head}…`;
}

export function TrafficPerOLTChart({ data }: { data: OLTSummary[] }) {
  const rows = [...data]
    .map((o) => ({
      name: shortOltName(o.name),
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
              <XAxis type="number" tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} unit=" G" tickFormatter={(v: number) => { const r = Math.round(v * 10) / 10; return Number.isInteger(r) ? String(r) : r.toFixed(1); }} />
              <YAxis type="category" dataKey="name" width={175} interval={0} tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} />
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
