'use client';

import React from 'react';
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip } from 'recharts';
import { useTranslation } from '@/lib/i18n';
import type { OpticalSummary, RxDistribution } from '@/lib/mock-data';

interface Props {
  data: OpticalSummary;
  /** Bucket sebaran Rx (data sama dengan histogram) — ditampilkan ringkas
      di bawah legenda supaya bagian bawah kartu tidak kosong. */
  rxDistribution?: RxDistribution[];
}

/** Glass tooltip, matched to the Rx distribution panel beside it. */
const TOOLTIP_STYLE: React.CSSProperties = {
  background: 'var(--color-surface-1)',
  border: '1px solid rgba(87,172,191,0.28)',
  borderRadius: '0.375rem',
  boxShadow: '0 18px 40px -22px rgba(87,172,191,0.55)',
  backdropFilter: 'blur(10px)',
  padding: '0.5rem 0.625rem',
};

export function ONUStatusChart({ data, rxDistribution }: Props) {
  const { t } = useTranslation();

  const statusData = [
    { key: 'normal', label: t.normal, color: 'var(--color-noc-emerald)' },
    { key: 'warning', label: t.warning, color: 'var(--color-noc-amber)' },
    { key: 'critical', label: t.critical, color: 'var(--color-noc-rose)' },
    { key: 'very_critical', label: t.veryCritical, color: 'var(--color-noc-red-deep)' },
  ];

  const chartData = statusData.map((s) => ({
    key: s.key,
    name: s.label,
    value: data[s.key as keyof OpticalSummary],
    color: s.color,
  }));

  const total = chartData.reduce((a, d) => a + d.value, 0);
  const pct = (v: number) => (total > 0 ? (v / total) * 100 : 0);
  const healthyPct = pct(data.normal);

  // The donut's arcs aren't reachable as text, so the composition is restated
  // once for assistive tech (a11y: chart-alt-text).
  const summary = `${t.opticalHealthTitle} — ${chartData
    .map((d) => `${d.name}: ${d.value} (${pct(d.value).toFixed(1)}%)`)
    .join(', ')}`;

  return (
    <div className="chart-card flex min-w-0 flex-col p-4">
      <div className="flex items-start justify-between gap-3 mb-4">
        <div className="min-w-0">
          <h3 className="section-title">{t.opticalHealthTitle}</h3>
          <p className="section-subtitle">{t.opticalHealthSubtitle}</p>
        </div>
        {/* Headline health read — colour follows the same thresholds as the KPI tiles */}
        <span
          className="chart-chip chart-chip-accent flex-shrink-0"
          style={{
            color: healthyPct >= 90 ? 'var(--color-noc-emerald)' : healthyPct >= 75 ? 'var(--color-noc-amber)' : 'var(--color-noc-rose)',
          }}
        >
          {healthyPct.toFixed(1)}%
          <span className="font-normal opacity-80">{t.labelHealthy}</span>
        </span>
      </div>

      {/* Legend stacked below the donut (was side-by-side): the side layout min-content (184px donut + gap + flex-shrink-0 4-digit counts) exceeded the ~327px grid track at 1920px, so the card overflowed its track and legend digits were clipped at the viewport edge. Stacked, the legend gets the full card width. */}
      <div className="flex min-h-0 flex-1 flex-col items-center justify-between gap-4">
        {/* Donut + HUD chrome */}
        <div
          className="chart-plot h-[184px] w-[184px] relative flex-shrink-0 grid place-items-center"
          role="img"
          aria-label={summary}
        >
          {/* Decorative rings sit under the arcs; they encode nothing */}
          <div className="chart-ring-gauge" aria-hidden="true" />
          <div className="chart-ring-track" aria-hidden="true" />
          <div className="chart-ring-core" aria-hidden="true" />

          <div className="absolute inset-0 z-10">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <defs>
                  {chartData.map((entry) => (
                    <linearGradient
                      key={entry.key}
                      id={`onu-grad-${entry.key}`}
                      x1="0"
                      y1="0"
                      x2="1"
                      y2="1"
                    >
                      <stop offset="0%" stopColor={entry.color} stopOpacity={1} />
                      <stop offset="100%" stopColor={entry.color} stopOpacity={0.45} />
                    </linearGradient>
                  ))}
                </defs>
                <Pie
                  data={chartData}
                  cx="50%"
                  cy="50%"
                  innerRadius={54}
                  outerRadius={74}
                  paddingAngle={3}
                  dataKey="value"
                  stroke="none"
                  startAngle={90}
                  endAngle={-270}
                >
                  {chartData.map((entry) => (
                    <Cell
                      key={`cell-${entry.key}`}
                      fill={`url(#onu-grad-${entry.key})`}
                      stroke={entry.color}
                      strokeOpacity={0.5}
                      strokeWidth={1}
                    />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  itemStyle={{
                    color: 'var(--color-text-primary)',
                    fontFamily: 'var(--font-jetbrains)',
                    fontSize: '0.75rem',
                    padding: 0,
                  }}
                  formatter={(value, name) =>
                    [`${value} (${pct(value as number).toFixed(1)}%)`, name as string] as [string, string]
                  }
                />
              </PieChart>
            </ResponsiveContainer>
          </div>

          {/* Centre readout — pointer-events-none so it never eats arc hovers */}
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center pointer-events-none">
            <span className="font-mono text-[1.75rem] leading-8 font-bold tracking-tight text-text-primary metric-glow">
              {total}
            </span>
            {/* fix1: total di sini hanya ONU yang Rx-nya terukur (591 di
                live check), bukan total terdaftar (710) — label lama
                "Total ONU" membuat angka ini terlihat bertentangan. */}
            <span className="label-caps text-[0.55rem] text-text-muted">{t.rxMeasuredOnu}</span>
          </div>
        </div>

        {/* Legend — each row doubles as a share meter */}
        <ul className="flex flex-col gap-2.5 w-full min-w-0 list-none">
          {chartData.map((item) => (
            <li key={item.key} style={{ color: item.color }}>
              <div className="flex items-center justify-between gap-2 mb-1">
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="w-1.5 h-3.5 rounded-sm flex-shrink-0"
                    style={{
                      background: 'currentColor',
                      boxShadow: '0 0 8px color-mix(in srgb, currentColor 60%, transparent)',
                    }}
                    aria-hidden="true"
                  />
                  <span className="font-mono text-xs text-text-secondary truncate">{item.name}</span>
                </div>
                <div className="flex items-baseline gap-1.5 flex-shrink-0">
                  <span className="font-mono text-xs font-semibold text-text-primary tabular-nums">
                    {item.value}
                  </span>
                  <span className="font-mono text-[0.625rem] text-text-muted tabular-nums">
                    {pct(item.value).toFixed(1)}%
                  </span>
                </div>
              </div>
              <div className="chart-legend-track">
                <div className="chart-legend-fill" style={{ width: `${pct(item.value)}%` }} />
              </div>
            </li>
          ))}
        </ul>

        {/* Sebaran Rx ringkas — angka per bucket, supaya bagian bawah kartu
            (yang tadinya kosong ~40% karena kartu ketarik setinggi panel
            ALARM PER OLT di sebelahnya) terisi data asli. */}
        {rxDistribution && rxDistribution.length > 0 && (
          <div className="w-full min-w-0 border-t border-border pt-3">
            <p className="label-caps mb-2 text-text-muted">Sebaran Rx (dBm)</p>
            <ul className="flex flex-col gap-1.5 list-none">
              {rxDistribution.map((b) => {
                const max = Math.max(1, ...rxDistribution.map((x) => x.count));
                return (
                  <li key={b.range} className="flex items-center gap-2">
                    <span className="w-20 flex-shrink-0 font-mono text-[0.625rem] text-text-muted tabular-nums">{b.range}</span>
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/[0.06]">
                      <span className="block h-full rounded-full bg-noc-cyan/70" style={{ width: `${(b.count / max) * 100}%` }} />
                    </span>
                    <span className="w-10 flex-shrink-0 text-right font-mono text-[0.625rem] text-text-primary tabular-nums">{b.count}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
