'use client';

import React from 'react';
import { cn } from '@/lib/utils';

type KPIStatus = 'online' | 'warning' | 'critical' | 'offline';

interface KPICardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  delta?: { value: string; positive: boolean } | null;
  status?: KPIStatus;
  icon?: React.ReactNode;

}

export function KPICard({ title, value, subtitle, delta, status }: KPICardProps) {
  return (
    <div className="metric-card flex flex-col p-4">
      <div className="flex flex-1 flex-col gap-3">
        <div className="flex items-center justify-between gap-3">
          <span className="metric-label min-w-0 truncate">{title}</span>
          {status && (
            <span className={cn('metric-status', `metric-status-${status}`)}>
              <span aria-hidden="true" className="metric-status-dot" />
              {status}
            </span>
          )}
        </div>

        <div className="metric-display break-token">{value}</div>

        {(delta || subtitle) && (
          <div className="mt-auto flex flex-wrap items-center gap-x-2 gap-y-1">
            {delta && (
              <span className={cn(
                'font-mono text-xs font-medium tabular-nums',
                delta.positive ? 'text-noc-emerald' : 'text-noc-rose'
              )}>
                <span aria-hidden="true">{delta.positive ? '+' : '?'} </span>
                {delta.value}
              </span>
            )}
            {subtitle && <span className="metric-sub truncate">{subtitle}</span>}
          </div>
        )}
      </div>
    </div>
  );
}
