'use client';

// ============================================================
// JOGO-MON — OLT Fleet Table (Gemini redesign)
// Tabel "Armada OLT": filter vendor + kolom search (baru), kolom
// Area / Vendor / ONU Lemah / Alarm (ala Gemini). "Rx Rata-Rata"
// TIDAK ditampilkan — API tidak punya field itu, jadi dipakai
// low_rx_onu (ONU Lemah, data asli). Semua angka dari API asli.
// ============================================================

import React, { useMemo, useState } from 'react';
import Link from 'next/link';
import { cn, formatTraffic, getBeaconClass } from '@/lib/utils';
import { useTranslation } from '@/lib/i18n';
import type { OLTSummary } from '@/lib/mock-data';

interface Props {
  data: OLTSummary[];
}

/** Normalisasi nama vendor untuk filter ("HSGQ-E04MID" → "HSGQ"). */
function vendorKey(v: string): string {
  const u = v.toUpperCase();
  if (u.startsWith('HSGQ')) return 'HSGQ';
  if (u.startsWith('VSOL')) return 'VSOL';
  if (u.startsWith('HIOSO')) return 'HIOSO';
  if (u.startsWith('C-DATA') || u.startsWith('CDATA')) return 'C-Data';
  if (u.startsWith('GPON')) return 'GPON';
  return v;
}

export function OLTFleetTable({ data }: Props) {
  const { t } = useTranslation();
  const [sortBy, setSortBy] = useState<'name' | 'ip_address' | null>(null);
  const [sortDirection, setSortDirection] = useState<'asc' | 'desc'>('asc');
  const [vendor, setVendor] = useState<string>('all');
  const [search, setSearch] = useState('');

  const vendors = useMemo(() => {
    const seen = new Set<string>();
    data.forEach((o) => seen.add(vendorKey(o.vendor)));
    return Array.from(seen).sort((a, b) => a.localeCompare(b));
  }, [data]);

  function toggleSort(column: 'name' | 'ip_address') {
    if (sortBy === column) {
      setSortDirection((direction) => direction === 'asc' ? 'desc' : 'asc');
    } else {
      setSortBy(column);
      setSortDirection('asc');
    }
  }

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    let out = data.filter((o) => {
      if (vendor !== 'all' && vendorKey(o.vendor) !== vendor) return false;
      if (q && !`${o.name} ${o.ip_address} ${o.vendor}`.toLowerCase().includes(q)) return false;
      return true;
    });
    if (sortBy) {
      out = [...out].sort((a, b) => {
        const left = a[sortBy].toLocaleLowerCase();
        const right = b[sortBy].toLocaleLowerCase();
        const result = sortBy === 'ip_address'
          ? left.split('.').map(Number).reduce((n, part, index) => n + part * 256 ** (3 - index), 0)
            - right.split('.').map(Number).reduce((n, part, index) => n + part * 256 ** (3 - index), 0)
          : left.localeCompare(right, undefined, { numeric: true });
        return sortDirection === 'asc' ? result : -result;
      });
    }
    return out;
  }, [data, vendor, search, sortBy, sortDirection]);

  const sortButton = (label: string, column: 'name' | 'ip_address') => (
    <button
      type="button"
      onClick={() => toggleSort(column)}
      className="inline-flex items-center gap-1 text-left hover:text-navy-800"
      title={`Urutkan berdasarkan ${label}`}
    >
      {label}
      <span className="text-[0.6rem] text-navy-600">
        {sortBy === column ? (sortDirection === 'asc' ? '▲' : '▼') : '↕'}
      </span>
    </button>
  );

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4">
        <div>
          <h3 className="text-sm font-bold text-navy-800">{t.oltFleetTitle}</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            {t.fleetShownOfTotal.replace('{shown}', String(rows.length)).replace('{total}', String(data.length))}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label={t.oltFilterVendor}>
            <button
              type="button"
              onClick={() => setVendor('all')}
              aria-pressed={vendor === 'all'}
              className={cn(
                'rounded-full px-2.5 py-1 text-xs font-semibold transition-colors',
                vendor === 'all' ? 'bg-navy-800 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200',
              )}
            >
              {t.oltVendorAll}
            </button>
            {vendors.map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setVendor(v)}
                aria-pressed={vendor === v}
                className={cn(
                  'rounded-full px-2.5 py-1 text-xs font-semibold transition-colors',
                  vendor === v ? 'bg-navy-800 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200',
                )}
              >
                {v}
              </button>
            ))}
          </div>
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t.oltSearchPlaceholder}
            aria-label={t.oltSearchLabel}
            className="w-48 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-navy-800 focus:outline-none"
          />
        </div>
      </div>

      <div className="mt-3 overflow-x-auto px-2 pb-2">
        {rows.length === 0 ? (
          <p className="px-2 py-8 text-center text-sm text-slate-500">{t.oltNoMatch}</p>
        ) : (
          <table className="noc-table w-full text-sm">
            <thead>
              <tr>
                <th>{sortButton(t.colOltName, 'name')}</th>
                <th>{t.fleetColArea}</th>
                <th>{t.colVendor}</th>
                <th>{t.colOnuTotal}</th>
                <th>{t.fleetColWeakOnu}</th>
                <th>{t.colTraffic}</th>
                <th>{t.colAlarms}</th>
                <th>{t.colStatus}</th>
                <th className="text-right">{t.colAction}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((olt) => (
                <tr key={olt.id}>
                  <td className="cell-wrap">
                    <Link href={`/olt/${olt.id}`} className="font-bold text-navy-800 hover:underline">
                      {olt.name}
                    </Link>
                    <div className="font-mono text-[0.65rem] text-slate-500">{sortButton(olt.ip_address, 'ip_address')}</div>
                  </td>
                  <td className="whitespace-nowrap text-slate-700">{olt.group || t.oltGroupUngrouped}</td>
                  <td>
                    <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[0.6875rem] font-semibold text-slate-700">
                      {vendorKey(olt.vendor)}
                    </span>
                  </td>
                  <td className="whitespace-nowrap">
                    <span className="font-mono text-sm font-bold text-emerald-600 tabular-nums">{olt.online_onu}</span>
                    <span className="text-slate-500"> / {olt.total_onu}</span>
                    {olt.offline_onu > 0 && (
                      <span className="ml-2 font-mono text-[0.65rem] text-rose-600">({olt.offline_onu} off)</span>
                    )}
                    {/* fix1 — Ngawen dkk: 0/0 ONU tapi trafik uplink > 0. Trafik
                        berasal dari interface uplink OLT (SNMP), BUKAN dari
                        jumlah ONU; counter ONU-nya dari baris PON yang belum
                        ter-polling. Jangan samarkan sebagai 0 ONU yang normal. */}
                    {olt.total_onu === 0 && (olt.traffic_in_mbps + olt.traffic_out_mbps) > 0 && (
                      <span
                        className="mt-1 block font-mono text-[0.65rem] text-amber-600"
                        title="Trafik ini dari interface uplink OLT (SNMP). Counter ONU OLT ini belum ada karena baris PON-nya belum ter-polling — bukan berarti OLT tidak melayani pelanggan."
                      >
                        ⚠ data ONU belum ter-polling
                      </span>
                    )}
                  </td>
                  <td>
                    <span className={cn(
                      'font-mono text-sm font-bold tabular-nums',
                      olt.low_rx_onu > 0 ? 'text-amber-600' : 'text-slate-400',
                    )}>
                      {olt.low_rx_onu}
                    </span>
                  </td>
                  <td>
                    {olt.status === 'online' ? (
                      <div className="whitespace-nowrap font-mono text-xs">
                        <span className="font-medium text-navy-800">↓ {formatTraffic(olt.traffic_in_mbps)}</span>
                        <span className="mx-1.5 text-slate-400">|</span>
                        <span className="text-slate-600">↑ {formatTraffic(olt.traffic_out_mbps)}</span>
                      </div>
                    ) : (
                      <span className="font-mono text-xs text-slate-400">—</span>
                    )}
                  </td>
                  <td>
                    {olt.active_alarms > 0 ? (
                      <span className="inline-flex rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 font-mono text-xs font-bold text-rose-700 tabular-nums">
                        {olt.active_alarms}
                      </span>
                    ) : (
                      <span className="font-mono text-xs text-slate-400 tabular-nums">0</span>
                    )}
                  </td>
                  <td>
                    <div className="flex items-center gap-2">
                      <div className={getBeaconClass(olt.status)} />
                      <span className="font-mono text-xs capitalize text-slate-600">
                        {olt.status === 'online' ? t.online : olt.status === 'offline' ? t.offline : t.unknown}
                      </span>
                    </div>
                  </td>
                  <td className="text-right">
                    <Link
                      href={`/olt/${olt.id}`}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-navy-800 shadow-sm transition-colors hover:border-navy-800"
                    >
                      {t.btnDetail} →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
