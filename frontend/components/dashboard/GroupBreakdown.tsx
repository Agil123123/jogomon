'use client';

// ============================================================
// JOGO-MON — Group Breakdown (Gemini redesign)
// Kartu ringkasan per grup area, kompak ala mockup Gemini: nama area,
// "N OLT • N ONU", dan badge alarm. Kartu "Semua Area" (total gabungan,
// data asli) selalu pertama. Klik kartu memfilter dasbor ke area itu;
// klik kedua melepas filter. Semua angka dari API asli.
// ============================================================

import React from 'react';
import { useTranslation } from '@/lib/i18n';
import { OLT_GROUP_ALL, type OLTGroupSummary } from '@/lib/mock-data';

interface Props {
    data: OLTGroupSummary[];
    /** Grup yang sedang aktif di dasbor; `OLT_GROUP_ALL` = tidak ada. */
    selected: string;
    onSelect: (group: string) => void;
}

/** Grup dianggap bermasalah kalau ada OLT mati atau alarm kritis menumpuk —
 *  urutan pengecekan ini yang menentukan warna badge alarm. */
function groupSeverity(g: OLTGroupSummary): 'critical' | 'warning' | 'online' {
    if (g.offline_olt > 0) return 'critical';
    if (g.active_alarms > 0 || g.low_rx_onu > 0) return 'warning';
    return 'online';
}

const BADGE_STYLE: Record<'critical' | 'warning' | 'online', string> = {
    critical: 'border-rose-200 bg-rose-50 text-rose-700',
    warning: 'border-amber-200 bg-amber-50 text-amber-700',
    online: 'border-emerald-200 bg-emerald-50 text-emerald-700',
};

export function GroupBreakdown({ data, selected, onSelect }: Props) {
    const { t } = useTranslation();

    if (!data.length) return null;

    // Kartu "Semua Area" (total gabungan — data asli) selalu pertama,
    // diikuti grup-grup yang benar-benar ada di API.
    const total: OLTGroupSummary = {
        group: t.groupAllAreas,
        total_olt: data.reduce((a, g) => a + g.total_olt, 0),
        online_olt: data.reduce((a, g) => a + g.online_olt, 0),
        offline_olt: data.reduce((a, g) => a + g.offline_olt, 0),
        total_onu: data.reduce((a, g) => a + g.total_onu, 0),
        online_onu: data.reduce((a, g) => a + g.online_onu, 0),
        offline_onu: data.reduce((a, g) => a + g.offline_onu, 0),
        unknown_onu: data.reduce((a, g) => a + g.unknown_onu, 0),
        low_rx_onu: data.reduce((a, g) => a + g.low_rx_onu, 0),
        active_alarms: data.reduce((a, g) => a + g.active_alarms, 0),
        traffic_in_mbps: data.reduce((a, g) => a + g.traffic_in_mbps, 0),
        traffic_out_mbps: data.reduce((a, g) => a + g.traffic_out_mbps, 0),
    };
    const cards = [total, ...data];

    return (
        <section aria-label={t.groupBreakdownTitle}>
            <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                {cards.map((g) => {
                    const severity = groupSeverity(g);
                    const isTotal = g.group === t.groupAllAreas;
                    const isSelected = isTotal ? selected === OLT_GROUP_ALL : selected === g.group;

                    return (
                        <button
                            key={g.group}
                            type="button"
                            // Klik kedua pada grup aktif melepas filter — toggle, bukan
                            // jalan satu arah, supaya operator tidak perlu cari tombol reset.
                            onClick={() => onSelect(isTotal || isSelected ? OLT_GROUP_ALL : g.group)}
                            aria-pressed={isSelected}
                            className={`flex items-center justify-between gap-2 rounded-xl border bg-white px-4 py-2.5 text-left shadow-sm transition-colors duration-150 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-navy-800 ${
                                isSelected
                                    ? 'border-2 border-navy-800'
                                    : 'border-slate-200 hover:border-navy-300'
                            }`}
                        >
                            <span className="min-w-0">
                                <span className={`block truncate text-[11px] font-bold uppercase tracking-wider ${isSelected ? 'text-navy-800' : 'text-slate-500'}`}>
                                    {g.group}
                                </span>
                                <span className="mt-0.5 block truncate text-sm font-bold text-slate-900 tabular-nums">
                                    {g.total_olt} OLT • {g.total_onu} ONU
                                </span>
                            </span>
                            <span className={`flex-shrink-0 rounded-full border px-2 py-0.5 font-mono text-[0.6875rem] font-semibold tabular-nums ${BADGE_STYLE[severity]}`}>
                                {g.active_alarms} {t.colAlarms}
                            </span>
                        </button>
                    );
                })}
            </div>
        </section>
    );
}
