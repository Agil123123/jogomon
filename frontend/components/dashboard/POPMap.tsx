'use client';

// ============================================================
// JOGO-MON — POP Map (Gemini redesign)
// Peta skematik POP — kartu NAVY GELAP (sengaja, sesuai mockup Gemini),
// satu node per AREA (bukan per OLT) dengan OLT/ONU/alarm asli.
// Klik node memfilter dasbor ke area itu; "Reset Filter POP" melepasnya.
// Posisi node skematik (Purworejo barat — Kebumen — Klaten timur),
// bukan GPS.
// ============================================================

import React from 'react';
import { useTranslation } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { OLT_GROUP_ALL, type OLTSummary, type OLTGroupSummary } from '@/lib/mock-data';

/** Posisi skematik node per area (persen dari kotak peta). */
const NODE_POS: Record<string, { left: string; top: string }> = {
  Klaten: { left: '12%', top: '16%' },
  Kebumen: { left: '76%', top: '16%' },
  Purworejo: { left: '50%', top: '66%' },
};

/** Fallback untuk grup di luar tiga area di atas. */
function nodePos(group: string, index: number): { left: string; top: string } {
  if (NODE_POS[group]) return NODE_POS[group];
  const fallback = [
    { left: '12%', top: '16%' },
    { left: '76%', top: '16%' },
    { left: '50%', top: '66%' },
  ];
  return fallback[index % fallback.length];
}

function groupSeverity(g: OLTGroupSummary): 'critical' | 'warning' | 'online' {
  if (g.offline_olt > 0) return 'critical';
  if (g.active_alarms > 0 || g.low_rx_onu > 0) return 'warning';
  return 'online';
}

const NODE_STYLE: Record<'critical' | 'warning' | 'online', { border: string; dot: string; alarm: string }> = {
  critical: { border: 'border-rose-400/70', dot: 'bg-rose-400', alarm: 'text-rose-300' },
  warning: { border: 'border-amber-400/70', dot: 'bg-amber-400', alarm: 'text-amber-300' },
  online: { border: 'border-emerald-400/70', dot: 'bg-emerald-400', alarm: 'text-emerald-300' },
};

interface Props {
  olts: OLTSummary[];
  groups: OLTGroupSummary[];
  selectedGroup: string;
  onSelectGroup: (group: string) => void;
}

export function POPMap({ olts, groups, selectedGroup, onSelectGroup }: Props) {
  const { t } = useTranslation();
  const isFiltered = selectedGroup !== OLT_GROUP_ALL;

  return (
    <div className="flex h-full flex-col rounded-xl border border-navy-800 bg-navy-950 p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-white">{t.mapTitle}</h3>
          <p className="mt-0.5 text-xs text-slate-400">{t.mapSubtitle}</p>
        </div>
        <span className="rounded-full border border-navy-700 bg-navy-900 px-2 py-0.5 font-mono text-[0.6875rem] font-semibold text-slate-300">
          {groups.length} {t.mapAreas}
        </span>
      </div>

      <div className="relative mt-3 h-52 overflow-hidden rounded-lg border border-navy-800 bg-navy-900">
        {/* grid skematik */}
        <div
          className="absolute inset-0"
          aria-hidden="true"
          style={{
            backgroundImage:
              'linear-gradient(rgba(148,163,184,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(148,163,184,0.08) 1px, transparent 1px)',
            backgroundSize: '28px 28px',
          }}
        />
        {/* backbone: Klaten — Core — Kebumen, Core — Purworejo */}
        <svg className="absolute inset-0 h-full w-full" aria-hidden="true" preserveAspectRatio="none" viewBox="0 0 100 100">
          <polyline points="18,22 50,44 82,22" fill="none" stroke="rgba(245,166,9,0.5)" strokeWidth="0.5" strokeDasharray="2 2" />
          <polyline points="50,44 50,72" fill="none" stroke="rgba(245,166,9,0.5)" strokeWidth="0.5" strokeDasharray="2 2" />
        </svg>
        {/* label Core Backbone di tengah */}
        <span className="absolute left-1/2 top-[40%] z-10 -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-md border border-navy-700 bg-navy-800 px-2 py-1 font-mono text-[0.6rem] font-semibold uppercase tracking-widest text-slate-300">
          {t.mapCoreBackbone}
        </span>

        {groups.map((g, i) => {
          const severity = groupSeverity(g);
          const style = NODE_STYLE[severity];
          const pos = nodePos(g.group, i);
          const active = selectedGroup === g.group;
          return (
            <button
              key={g.group}
              type="button"
              onClick={() => onSelectGroup(active ? OLT_GROUP_ALL : g.group)}
              aria-pressed={active}
              title={`${g.group} · ${g.total_olt} OLT · ${g.total_onu} ONU · ${g.active_alarms} alarm`}
              className={cn(
                'absolute z-10 -translate-x-1/2 -translate-y-1/2 rounded-lg border bg-navy-950/90 px-2.5 py-1.5 text-left shadow-lg backdrop-blur-sm transition-colors hover:bg-navy-900',
                style.border,
                active && 'ring-2 ring-amber-400',
              )}
              style={{ left: pos.left, top: pos.top }}
            >
              <span className="flex items-center gap-1.5">
                <span aria-hidden="true" className={cn('h-2 w-2 flex-shrink-0 rounded-full', style.dot)} />
                <span className="font-mono text-[0.6875rem] font-bold uppercase tracking-wider text-white">
                  {g.group}
                </span>
              </span>
              <span className="mt-0.5 block font-mono text-[0.65rem] text-slate-300 tabular-nums">
                {g.total_olt} OLT • {g.total_onu.toLocaleString('id-ID')} ONU
              </span>
              <span className={cn('block font-mono text-[0.65rem] font-semibold tabular-nums', style.alarm)}>
                {g.active_alarms} {t.colAlarms}
              </span>
            </button>
          );
        })}
      </div>

      <div className="mt-3 flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs text-slate-300">
          <span aria-hidden="true" className="h-2 w-2 rounded-full bg-emerald-400" />
          {t.mapBackboneStatus}: <span className="font-semibold text-emerald-300">{t.normal}</span>
        </span>
        <button
          type="button"
          onClick={() => onSelectGroup(OLT_GROUP_ALL)}
          disabled={!isFiltered}
          className="rounded-md border border-navy-700 bg-navy-900 px-2.5 py-1 text-xs font-semibold text-slate-200 transition-colors hover:border-amber-400 hover:text-amber-300 disabled:cursor-default disabled:opacity-40"
        >
          {t.mapResetFilter}
        </button>
      </div>
    </div>
  );
}
