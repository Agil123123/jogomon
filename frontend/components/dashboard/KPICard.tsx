'use client';

import React from 'react';
import { cn } from '@/lib/utils';

type KPIStatus = 'online' | 'warning' | 'critical' | 'offline';

export interface KPIDetail {
  label: string;
  value: string;
  tone?: 'default' | 'critical' | 'warning' | 'online';
}

interface KPICardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  /** Compact real-data rows rendered above the spark slot (NOT a sparkline). */
  details?: KPIDetail[];
  delta?: { value: string; positive: boolean } | null;
  status?: KPIStatus;
  icon?: React.ReactNode;
  /** Optional trend series (e.g. hourly fleet totals) rendered as a sparkline. */
  spark?: number[];
  sparkColor?: string;
  /** Override the card accent color (icon chip / rail). Used by the light
      dashboard to give each KPI its own Gemini-style accent. */
  accent?: string;
  /** Extra classes on the card root (e.g. a coloured border for the
      alarm / weak-signal cards). */
  className?: string;
  /** Compact mode (Gemini dashboard): hide the fixed-height spark slot so
      the card is shorter. Default false = original behaviour. */
  compact?: boolean;
}

const SPARK_COLOR: Record<KPIStatus, string> = {
  online: 'var(--color-noc-emerald)',
  warning: 'var(--color-noc-amber)',
  critical: 'var(--color-noc-rose)',
  offline: 'var(--color-text-muted)',
};

function Sparkline({ data, color }: { data: number[]; color: string }) {
  if (data.length < 2) return null;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const w = 120;
  const h = 28;
  const points = data
    .map((v, i) => `${((i / (data.length - 1)) * w).toFixed(1)},${(h - 3 - ((v - min) / span) * (h - 6)).toFixed(1)}`)
    .join(' ');
  return (
    <svg className="kpi-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={w} cy={parseFloat(points.split(' ').pop()!.split(',')[1])} r="2.5" fill={color} />
    </svg>
  );
}

export function KPICard({ title, value, subtitle, delta, status, icon, spark, sparkColor, details, accent, className, compact }: KPICardProps) {
  const sparkAccent = sparkColor || (status ? SPARK_COLOR[status] : 'var(--color-noc-cyan)');
  return (
    <div
      className={cn('metric-card flex flex-col p-4', className)}
      style={accent ? ({ '--metric-accent': accent } as React.CSSProperties) : undefined}
    >
      <div className="metric-grid" aria-hidden="true" />
      <div className="metric-hud" aria-hidden="true" />
      <div className="relative z-10 flex flex-1 flex-col gap-3">
        <div className="flex items-center justify-between gap-3">
          <span className="metric-label min-w-0 truncate">{title}</span>
          {icon ? (
            <span className="metric-card-icon" aria-hidden="true">{icon}</span>
          ) : status ? (
            <span className={cn('metric-status', `metric-status-${status}`)}>
              <span aria-hidden="true" className="metric-status-dot" />
              {status}
            </span>
          ) : null}
        </div>

        <div className="metric-display break-token">{value}</div>

        {(delta || subtitle || status) && (
          <div className="mt-auto flex flex-wrap items-center gap-x-2 gap-y-1">
            {status && (
              <span className={cn('metric-status', `metric-status-${status}`)}>
                <span aria-hidden="true" className="metric-status-dot" />
                {status}
              </span>
            )}
            {delta && (
              <span className={cn(
                'font-mono text-xs font-medium tabular-nums',
                delta.positive ? 'text-noc-emerald' : 'text-noc-rose'
              )}>
                <span aria-hidden="true">{delta.positive ? '+' : '?'} </span>
                {delta.value}
              </span>
            )}
            {subtitle && <span className="metric-sub min-h-8 min-w-0 flex-1 leading-snug line-clamp-3">{subtitle}</span>}
          </div>
        )}

        {details && details.length > 0 && (
          <ul className="mt-1 flex flex-col gap-1 list-none">
            {details.map((d) => (
              <li key={d.label} className="flex items-center justify-between gap-2 font-mono text-[0.6875rem]">
                <span className="text-text-muted">{d.label}</span>
                <span
                  className={cn(
                    'font-medium tabular-nums',
                    d.tone === 'critical' ? 'text-noc-rose' : d.tone === 'warning' ? 'text-noc-amber' : d.tone === 'online' ? 'text-noc-emerald' : 'text-text-primary',
                  )}
                >
                  {d.value}
                </span>
              </li>
            ))}
          </ul>
        )}

        {/* Fixed-height spark slot (28px = .kpi-spark): keeps all four KPI
            cards the same height and the subtitles aligned, whether or not
            this card has a sparkline. Hidden in compact mode. */}
        {!compact && (
          <div className="mt-1 h-7">
            {spark && spark.length > 1 && <Sparkline data={spark} color={sparkAccent} />}
          </div>
        )}
      </div>
    </div>
  );
}
