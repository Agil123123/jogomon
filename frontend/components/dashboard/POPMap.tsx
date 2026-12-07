'use client';

import React from 'react';
import { cn } from '@/lib/utils';
import type { OLTSummary, OLTGroupSummary } from '@/lib/mock-data';

/** Schematic local POP map: Purworejo (west) — Kebumen — Klaten (east).
 *  Real OLT positions are not stored, so markers are placed schematically
 *  around their group anchor — the map shows status + group, not GPS. */
const GROUP_ANCHOR: Record<string, { x: number; y: number }> = {
  Purworejo: { x: 16, y: 62 },
  Kebumen: { x: 46, y: 46 },
  Klaten: { x: 78, y: 36 },
};

function anchorFor(group: string): { x: number; y: number } {
  return GROUP_ANCHOR[group] || { x: 50, y: 50 };
}

interface Props {
  olts: OLTSummary[];
  groups: OLTGroupSummary[];
  selectedGroup: string;
  onSelectGroup: (group: string) => void;
}

export function POPMap({ olts, groups, selectedGroup, onSelectGroup }: Props) {
  const anchors = Object.entries(GROUP_ANCHOR);
  // Polish #10: posisi lama memakai indeks GLOBAL (i%3 -> x ±7, y ±6) ->
  // hanya 6 posisi per anchor; ~13 OLT Kebumen menumpuk 2-3 per titik.
  // Sekarang grid per-GRUP (4 kolom x N baris, langkah 8%/10%) — tiap
  // marker punya posisi sendiri. Peta tetap skematik, bukan GPS.
  const perGroupIdx = new Map<string, number>();
  const groupPos = new Map<string, { x: number; y: number }>();
  for (const olt of olts) {
    const j = perGroupIdx.get(olt.group) ?? 0;
    perGroupIdx.set(olt.group, j + 1);
    const a = anchorFor(olt.group);
    const col = j % 4;
    const row = Math.floor(j / 4);
    const rows = Math.ceil((olts.filter((o) => o.group === olt.group).length) / 4);
    const x = Math.min(94, Math.max(6, a.x + (col - 1.5) * 8));
    const y = Math.min(88, Math.max(10, a.y + (row - (rows - 1) / 2) * 11));
    groupPos.set(olt.id, { x, y });
  }
  return (
    <div className="chart-card p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="section-title">Sebaran POP / OLT</h3>
          <p className="section-subtitle">Purworejo — Kebumen — Klaten · klik marker untuk filter grup</p>
        </div>
        <span className="chart-chip" style={{ color: 'var(--color-noc-cyan)' }}>{olts.length} OLT</span>
      </div>

      <div className="relative mt-3 h-64 overflow-hidden rounded-2xl border border-border bg-surface-2">
        {/* schematic grid + backbone */}
        <div className="absolute inset-0" aria-hidden="true"
          style={{ backgroundImage: 'linear-gradient(rgba(87,172,191,0.07) 1px, transparent 1px), linear-gradient(90deg, rgba(87,172,191,0.07) 1px, transparent 1px)', backgroundSize: '28px 28px' }} />
        <svg className="absolute inset-0 h-full w-full" aria-hidden="true" preserveAspectRatio="none" viewBox="0 0 100 100">
          <polyline points="16,62 46,46 78,36" fill="none" stroke="rgba(87,172,191,0.45)" strokeWidth="0.6" strokeDasharray="3 2" />
        </svg>
        {anchors.map(([name, a]) => (
          // Bonus (ii): label grup ("KLATEN") sempat tertutup marker "140" —
          // marker baris bawah grup berada di y anchor+11% dan setengah
          // tinggi marker (~6%) mencapai y anchor+17%, sementara label di
          // anchor+16%. Geser label ke anchor+20% + beri z-10 dan background
          // supaya tetap terbaca walau bersinggungan dengan marker.
          <span key={name} className="absolute z-10 -translate-x-1/2 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[0.6rem] uppercase tracking-widest text-text-muted" style={{ left: `${a.x}%`, top: `${a.y + 20}%` }}>
            {name}
          </span>
        ))}
        {olts.map((olt) => {
          const pos = groupPos.get(olt.id) ?? anchorFor(olt.group);
          const { x, y } = pos;
          const cls = olt.status === 'online' ? 'pop-marker-online' : olt.status === 'offline' ? 'pop-marker-critical' : 'pop-marker-warning';
          return (
            <button
              key={olt.id}
              type="button"
              className={cn('pop-marker', cls)}
              style={{ left: `${x}%`, top: `${y}%` }}
              title={`${olt.name} · ${olt.group} · ${olt.status} · ${olt.online_onu}/${olt.total_onu} ONU`}
              aria-label={`${olt.name}, ${olt.group}, ${olt.status}`}
              onClick={() => onSelectGroup(olt.group)}
            >
              {olt.online_onu}
            </button>
          );
        })}
      </div>

      <div className="mt-3 grid grid-cols-3 gap-2">
        {groups.map((g) => {
          const active = selectedGroup === g.group;
          return (
            <button
              key={g.group}
              type="button"
              onClick={() => onSelectGroup(g.group)}
              aria-pressed={active}
              className={cn(
                'rounded-xl border p-2 text-left transition-colors',
                active ? 'border-noc-cyan/50 bg-noc-cyan/10' : 'border-border bg-surface-2 hover:border-noc-cyan/25'
              )}
            >
              <span className="block truncate font-mono text-[0.65rem] uppercase tracking-wider text-text-secondary">{g.group}</span>
              <span className="mt-0.5 block font-mono text-sm font-bold text-text-primary tabular-nums">
                {g.online_onu}<span className="text-text-muted">/{g.total_onu}</span>
              </span>
              <span className="block font-mono text-[0.6rem] text-text-muted">{g.active_alarms} alarm · {g.total_olt} OLT</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
