'use client';

import React, { useMemo, useState } from 'react';
import Link from 'next/link';
import { cn, timeAgo, formatUptime, getBeaconClass, formatTraffic } from '@/lib/utils';
import { useTranslation } from '@/lib/i18n';
import type { OLTSummary } from '@/lib/mock-data';

interface Props {
  data: OLTSummary[];
}

export function OLTFleetTable({ data }: Props) {
  const { t } = useTranslation();
  const [sortBy, setSortBy] = useState<'name' | 'ip_address' | null>(null);
  const [sortDirection, setSortDirection] = useState<'asc' | 'desc'>('asc');

  function toggleSort(column: 'name' | 'ip_address') {
    if (sortBy === column) {
      setSortDirection((direction) => direction === 'asc' ? 'desc' : 'asc');
    } else {
      setSortBy(column);
      setSortDirection('asc');
    }
  }

  const sortedData = useMemo(() => {
    if (!sortBy) return data;
    return [...data].sort((a, b) => {
      const left = a[sortBy].toLocaleLowerCase();
      const right = b[sortBy].toLocaleLowerCase();
      const result = sortBy === 'ip_address'
        ? left.split('.').map(Number).reduce((n, part, index) => n + part * 256 ** (3 - index), 0)
          - right.split('.').map(Number).reduce((n, part, index) => n + part * 256 ** (3 - index), 0)
        : left.localeCompare(right, undefined, { numeric: true });
      return sortDirection === 'asc' ? result : -result;
    });
  }, [data, sortBy, sortDirection]);

  const sortButton = (label: string, column: 'name' | 'ip_address') => (
    <button
      type="button"
      onClick={() => toggleSort(column)}
      className="inline-flex items-center gap-1 text-left hover:text-noc-cyan"
      title={`Urutkan berdasarkan ${label}`}
    >
      {label}
      <span className="text-[0.6rem] text-noc-cyan">
        {sortBy === column ? (sortDirection === 'asc' ? '▲' : '▼') : '↕'}
      </span>
    </button>
  );

  return (
    <div className="noc-card overflow-hidden">
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <div className="flex items-center gap-2">
          <div className="beacon beacon-online" />
          <h3 className="section-title">{t.oltFleetTitle}</h3>
        </div>
        <span className="font-mono text-xs text-text-muted">{data.length} OLT</span>
      </div>
      <div className="overflow-x-auto">
        <table className="noc-table">
          <thead>
            <tr>
              <th>{t.colStatus}</th>
              <th>{sortButton(t.colOltName, 'name')}</th>
              <th>{sortButton(t.colIp, 'ip_address')}</th>
              <th>{t.colOnuTotal}</th>
              <th>{t.colTraffic}</th>
              <th>Kesehatan</th>
              <th>{t.colUptime}</th>
              <th className="text-right">{t.colAction}</th>
            </tr>
          </thead>
          <tbody>
            {sortedData.map((olt) => (
              <tr key={olt.id} className="hover:bg-surface-2 transition-colors">
                <td>
                  <div className="flex items-center gap-2">
                    <div className={getBeaconClass(olt.status)} />
                    <span className="font-mono text-xs capitalize text-text-secondary">
                      {olt.status === 'online' ? t.online : t.offline}
                    </span>
                  </div>
                </td>
                <td className="cell-wrap">
                  <Link
                    href={`/olt/${olt.id}`}
                    className="text-lg font-bold text-noc-cyan hover:underline"
                  >
                    {olt.name}
                  </Link>
                  <div className="text-[0.65rem] text-text-muted font-mono">{olt.vendor}</div>
                </td>
                <td className="text-text-secondary font-mono text-xs">{olt.ip_address}</td>
                <td>
                  <span className="text-lg font-bold text-noc-emerald">{olt.online_onu}</span>
                  <span className="text-text-muted"> / {olt.total_onu}</span>
                  {olt.offline_onu > 0 && (
                    <span className="ml-2 font-mono text-[0.65rem] text-noc-rose">
                      ({olt.offline_onu} off)
                    </span>
                  )}
                  {/* fix1 — Ngawen dkk: 0/0 ONU tapi trafik uplink > 0. Trafik
                      berasal dari interface uplink OLT (SNMP), BUKAN dari
                      jumlah ONU; counter ONU-nya dari baris PON yang belum
                      ter-polling. Jangan samarkan sebagai 0 ONU yang normal
                      — tandai supaya NOC tahu datanya belum lengkap. */}
                  {olt.total_onu === 0 && (olt.traffic_in_mbps + olt.traffic_out_mbps) > 0 && (
                    <span
                      className="mt-1 block font-mono text-[0.65rem] text-noc-amber"
                      title="Trafik ini dari interface uplink OLT (SNMP). Counter ONU OLT ini belum ada karena baris PON-nya belum ter-polling — bukan berarti OLT tidak melayani pelanggan."
                    >
                      ⚠ data ONU belum ter-polling
                    </span>
                  )}
                </td>
                {/* Traffic Column */}
                <td>
                  {olt.status === 'online' ? (
                    <div className="font-mono text-xs">
                      <span className="text-noc-cyan font-medium">↓ {formatTraffic(olt.traffic_in_mbps)}</span>
                      <span className="text-text-muted mx-1.5">|</span>
                      <span className="text-text-secondary">↑ {formatTraffic(olt.traffic_out_mbps)}</span>
                    </div>
                  ) : (
                    <span className="font-mono text-xs text-text-muted">—</span>
                  )}
                </td>
                {/* Kesehatan ONU: dot + bar + % (menggantikan kolom CPU &
                    Suhu yang selalu "—" di perangkat ini). */}
                <td>
                  {(() => {
                    const pct = olt.total_onu > 0 ? Math.round((olt.online_onu / olt.total_onu) * 100) : 0;
                    const color = pct >= 95 ? 'var(--color-noc-emerald)' : pct >= 85 ? 'var(--color-noc-amber)' : 'var(--color-noc-rose)';
                    return (
                      <div className="flex min-w-24 items-center gap-2">
                        <span className="h-2 w-2 flex-shrink-0 rounded-full" style={{ background: color }} aria-hidden="true" />
                        <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-2">
                          <span className="block h-full rounded-full" style={{ width: `${pct}%`, background: color }} />
                        </span>
                        <span className="font-mono text-xs font-semibold text-text-primary tabular-nums">{pct}%</span>
                      </div>
                    );
                  })()}
                </td>
                {/* fix1: kolom ini sebelumnya menampilkan timeAgo(last_poll)
                    di bawah header "Uptime" — label yang salah. Uptime asli
                    tersedia di API (olt.uptime, detik); polling terakhir
                    tetap ditampilkan kecil di bawahnya. */}
                <td className="font-mono text-xs text-text-secondary">
                  <span className="text-text-primary">{formatUptime(olt.uptime)}</span>
                  <span className="mt-0.5 block text-[0.65rem] text-text-muted">poll {timeAgo(olt.last_poll)}</span>
                </td>
                <td className="text-right">
                  <Link
                    href={`/olt/${olt.id}`}
                    className="btn-ghost text-xs px-2.5 py-1 text-noc-cyan"
                  >
                    {t.btnDetail} →
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
