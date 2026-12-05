'use client';

// ============================================================
// JOGO-MON — Traffic Trend Chart (Gemini redesign)
// Line 24 jam: 2 garis saja — Download (navy) & Upload (amber), sesuai
// mockup Gemini. Garis "Total" (dashed) dihapus — redundan.
// Chip "Puncak" = total_gbps tertinggi di 24 jam (data asli).
// ============================================================

import React from 'react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend,
} from 'recharts';
import { useTranslation } from '@/lib/i18n';
import type { TrafficHistoryPoint } from '@/lib/mock-data';

export function TrafficTrendChart({ data }: { data: TrafficHistoryPoint[] }) {
  const { t } = useTranslation();
  // fix1: kontras garis dinaikkan + domain dipangkas — garis lama (stroke 1.5-2,
  // grid 0.08, tick #8b949e) hampir tidak terbaca di hitam pekat.
  const maxVal = data.length ? Math.max(...data.map((d) => d.total_gbps)) : 0;
  // fix: margin kiri -8 menggeser chart 8px melewati tepi kiri container
  // (card overflow:hidden) + YAxis 44px terlalu sempit untuk "4.2 G"
  // -> digit depan tick atas terpotong. Lebar axis 60px (muat "12.5 G")
  // + margin kiri 0 memberi headroom nyata, bukan nudge 1px.
  // fix: sumbu-Y tanpa tickFormatter me-render float mentah
  // ("4.175649999999999 G") yang meluber dari lebar axis dan tampil
  // acak. Bulatkan plafon domain ke 0,1 dan format tick ke 1 desimal.
  const domainMax = Math.max(Math.ceil(maxVal * 1.15 * 10) / 10, 0.1);
  const formatGbpsTick = (v: number): string => {
    const r = Math.round(v * 10) / 10;
    return Number.isInteger(r) ? String(r) : r.toFixed(1);
  };
  return (
    <div className="chart-card flex flex-col p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="section-title">{t.trafficTrendTitle}</h3>
          <p className="section-subtitle">{t.trafficTrendSubtitle}</p>
        </div>
        <span className="chart-chip">
          {t.metricTrafficPeak}: <span className="font-bold text-noc-cyan tabular-nums">{maxVal.toFixed(2).replace('.', ',')} Gbps</span>
        </span>
      </div>
      <div className="chart-plot mt-3 flex-1 min-h-[240px]">
        <div className="relative z-10 h-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 24, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="2 6" stroke="rgba(148,163,184,0.16)" vertical={false} />
              <XAxis dataKey="time" tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={{ stroke: 'rgba(87,172,191,0.35)' }} tickLine={false} interval={3} tickMargin={8} height={32} />
              <YAxis tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} unit=" G" domain={[0, domainMax]} tickFormatter={formatGbpsTick} width={60} />
              <Tooltip
                contentStyle={{ background: 'var(--color-surface-1)', border: '1px solid rgba(87,172,191,0.35)', borderRadius: '0.5rem', backdropFilter: 'blur(10px)' }}
                labelStyle={{ color: 'var(--color-noc-cyan)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }}
                itemStyle={{ color: 'var(--color-text-primary)', fontFamily: 'var(--font-jetbrains)', fontSize: '0.75rem' }}
                formatter={(v) => `${Number(v).toFixed(2)} Gbps`}
              />
              <Legend wrapperStyle={{ fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }} />
              <Line type="monotone" dataKey="traffic_in_gbps" name={t.trafficDownload} stroke="var(--color-noc-cyan)" strokeWidth={3} dot={false} />
              <Line type="monotone" dataKey="traffic_out_gbps" name={t.trafficUpload} stroke="var(--color-noc-cyan-soft)" strokeWidth={3} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
