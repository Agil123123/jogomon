'use client';

import React from 'react';
import {
  ComposedChart, Bar, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import { useTranslation } from '@/lib/i18n';
import type { TrafficHistoryPoint } from '@/lib/mock-data';

/** Dense stem/lollipop throughput chart (SOC style): thin bars per hour
 *  plus a dashed average line. Data is the live traffic history. */
export function ThroughputStemChart({ data }: { data: TrafficHistoryPoint[] }) {
  const { t } = useTranslation();
  const totals = data.map((d) => d.total_gbps);
  const peak = totals.length ? Math.max(...totals) : 0;
  const avg = totals.length ? totals.reduce((a, b) => a + b, 0) / totals.length : 0;
  const current = totals.length ? totals[totals.length - 1] : 0;
  const chartData = data.map((d) => ({ ...d, avg: parseFloat(avg.toFixed(2)) }));
  // fix1: domain dipangkas ke 1.15x peak (dulu [0,'auto'] menyisakan ruang
  // kosong besar di atas), label sumbu-X dibuat jarang + muat penuh.
  // fix: sumbu-Y tanpa tickFormatter me-render float mentah
  // ("4.175649999999999 G") yang meluber dan tampil acak ("yyyyyyy").
  // Bulatkan plafon domain ke 0,1 dan format tick ke 1 desimal.
  // Margin kiri -8 + axis sempit juga memotong digit depan tick atas
  // (bug yang sama seperti TrafficTrendChart) -> lebar axis 60px
  // (muat "12.5 G") + margin kiri 0.
  const domainMax = Math.max(Math.ceil(peak * 1.15 * 10) / 10, 0.1);
  const formatGbpsTick = (v: number): string => {
    const r = Math.round(v * 10) / 10;
    return Number.isInteger(r) ? String(r) : r.toFixed(1);
  };

  return (
    <div className="chart-card flex flex-col p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="section-title">Throughput Total</h3>
          <p className="section-subtitle">Stem / lollipop per jam — {t.chartLast24h}</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <span className="chart-chip" style={{ color: 'var(--color-noc-cyan)' }}>Now {current.toFixed(2)} Gbps</span>
          <span className="chart-chip" style={{ color: 'var(--color-noc-cyan-soft)' }}>Avg {avg.toFixed(2)} Gbps</span>
          <span className="chart-chip" style={{ color: 'var(--color-noc-amber)' }}>Peak {peak.toFixed(2)} Gbps</span>
        </div>
      </div>
      <div className="chart-plot mt-3 flex-1 min-h-[240px]">
        <div className="relative z-10 h-full">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={chartData} margin={{ top: 8, right: 24, bottom: 0, left: 0 }}>
              <defs>
                <linearGradient id="stemGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--color-noc-cyan)" stopOpacity={0.95} />
                  <stop offset="100%" stopColor="var(--color-noc-cyan)" stopOpacity={0.15} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="2 6" stroke="rgba(148,163,184,0.16)" vertical={false} />
              <XAxis dataKey="time" tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={{ stroke: 'rgba(87,172,191,0.35)' }} tickLine={false} interval={3} tickMargin={8} />
              <YAxis tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} unit=" G" domain={[0, domainMax]} tickFormatter={formatGbpsTick} width={60} />
              <Tooltip
                contentStyle={{ background: 'var(--color-surface-1)', border: '1px solid rgba(87,172,191,0.35)', borderRadius: '0.5rem', backdropFilter: 'blur(10px)' }}
                labelStyle={{ color: 'var(--color-noc-cyan)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }}
                itemStyle={{ color: 'var(--color-text-primary)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.75rem' }}
                formatter={(v) => [`${Number(v).toFixed(2)} Gbps`, 'Total'] as [string, string]}
              />
              <Bar dataKey="total_gbps" fill="url(#stemGrad)" barSize={9} radius={[3, 3, 0, 0]} />
              <Line type="monotone" dataKey="avg" stroke="var(--color-noc-cyan-soft)" strokeWidth={2.5} strokeDasharray="5 4" dot={false} name="Rata-rata" />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
