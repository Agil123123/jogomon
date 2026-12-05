'use client';

// ============================================================
// JOGO-MON — Dashboard Utama (Gemini redesign, 5 Des 2026)
// Layout mengikuti mockup Gemini (tema TERANG, scope .dash-light):
// toolbar (area pills + polling 60 dtk + terakhir diperbarui + muat ulang)
// → kartu grup → 4 KPI → prioritas (tabel alarm + ONU lemah) → grafik
// (Rx, status ONU, tren traffic) → peta POP + traffic/OLT + alarm/OLT
// → tabel armada OLT. Semua data dari API asli — tidak ada angka karangan.
// Desain awal bisa dikembalikan via `git revert` (lihat backup di
// ~/workspace/dashboard-redesign/backup-orig/).
// ============================================================

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { KPICard } from '@/components/dashboard/KPICard';
import { RxDistributionChart } from '@/components/dashboard/RxDistributionChart';
import { ONUStatusChart } from '@/components/dashboard/ONUStatusChart';
import { TrafficPerOLTChart } from '@/components/dashboard/TrafficPerOLTChart';
import { TrafficTrendChart } from '@/components/dashboard/TrafficTrendChart';
import { POPMap } from '@/components/dashboard/POPMap';
import { AlarmsPerOLTChart } from '@/components/dashboard/AlarmsPerOLTChart';
import { OLTFleetTable } from '@/components/dashboard/OLTFleetTable';
import { AlarmTable } from '@/components/dashboard/AlarmTable';
import { WorstONUList } from '@/components/dashboard/WorstONUList';
import { GroupBreakdown } from '@/components/dashboard/GroupBreakdown';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import { useBranding } from '@/lib/branding';
import { useRouter } from 'next/navigation';
import {
  fetchKPI, fetchOpticalSummary, fetchRxDistribution,
  fetchWorstONUs, fetchOLTList, fetchAlarms, fetchTrafficHistory,
  fetchGroupSummaries, acknowledgeAlarm,
} from '@/lib/api';
import { OLT_GROUP_ALL } from '@/lib/mock-data';
import type {
  KPI, OpticalSummary, RxDistribution, WorstONU, OLTSummary, Alarm, TrafficHistoryPoint,
  OLTGroupSummary,
} from '@/lib/mock-data';

export default function DashboardPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const { t } = useTranslation();
  // White-label: logo + nama perusahaan dari /api/branding.
  const brand = useBranding();
  const router = useRouter();

  const [kpi, setKpi] = useState<KPI | null>(null);
  const [opticalSummary, setOpticalSummary] = useState<OpticalSummary | null>(null);
  const [rxDistribution, setRxDistribution] = useState<RxDistribution[]>([]);
  const [worstONUs, setWorstONUs] = useState<WorstONU[]>([]);
  const [olts, setOlts] = useState<OLTSummary[]>([]);
  const [alarms, setAlarms] = useState<Alarm[]>([]);
  const [trafficHistory, setTrafficHistory] = useState<TrafficHistoryPoint[]>([]);
  const [groupSummaries, setGroupSummaries] = useState<OLTGroupSummary[]>([]);
  /** Scope grup aktif. Semua agregat di halaman ini diturunkan dari nilai ini. */
  const [group, setGroup] = useState<string>(OLT_GROUP_ALL);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [ackBusyId, setAckBusyId] = useState<string | null>(null);

  useEffect(() => {
    hydrate();
  }, [hydrate]);

  // requestId: scope bisa berubah lagi sebelum fetch selesai; buang hasil
  // basi supaya data grup lama tidak menimpa pilihan terbaru.
  const requestIdRef = useRef(0);

  const loadData = useCallback(async () => {
    const myId = ++requestIdRef.current;
    try {
      // Ringkasan per grup selalu fleet-wide — kartu grup harus tetap
      // menampilkan wilayah lain meski dasbor sedang di-scope ke satu grup.
      // fetchAlarms tanpa active_only+limit hanya mengembalikan 100 baris
      // terbaru (default backend) — hitungan "aktif" dari situ tidak pernah
      // cocok dengan KPI COUNT(*) backend (fix1). Ambil set aktif penuh
      // (<=500) untuk hitungan + feed; KPI tetap jadi sumber angka agregat.
      const [k, os, rx, w, o, a, th, gs] = await Promise.all([
        fetchKPI(group),
        fetchOpticalSummary(group),
        fetchRxDistribution(group),
        fetchWorstONUs(10, group),
        fetchOLTList(group),
        fetchAlarms({ group, active_only: true, limit: 500 }),
        fetchTrafficHistory(group),
        fetchGroupSummaries(),
      ]);
      if (requestIdRef.current !== myId) return;
      setKpi(k);
      setOpticalSummary(os);
      setRxDistribution(rx);
      setWorstONUs(w);
      setOlts(o);
      setAlarms(a);
      setTrafficHistory(th);
      setGroupSummaries(gs);
      setLastUpdated(new Date());
    } catch (error) {
      console.error('Failed to load dashboard data:', error);
    } finally {
      if (requestIdRef.current === myId) setLoading(false);
    }
  }, [group]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) {
      router.push('/login');
      return;
    }
    loadData();
    // Auto-refresh tiap 60 detik (sama dengan siklus polling backend) supaya
    // angka di layar tidak basi sementara DB terus berubah.
    const timer = setInterval(loadData, 60000);
    return () => {
      requestIdRef.current++;
      clearInterval(timer);
    };
  }, [isAuthenticated, hasHydrated, router, loadData]);

  /** Tombol "Muat Ulang" di toolbar — refetch data asli, bukan cuma jam. */
  async function handleRefresh() {
    setRefreshing(true);
    try {
      await loadData();
    } finally {
      setRefreshing(false);
    }
  }

  /** Tombol "Tandai" di tabel alarm — memanggil API ack asli. Optimistic
      update di layar, lalu sinkronkan ulang dengan backend. */
  async function handleAck(alarmId: string) {
    setAlarms((prev) =>
      prev.map((a) =>
        a.id === alarmId ? { ...a, status: 'acknowledged', acknowledged_at: new Date().toISOString() } : a,
      ),
    );
    setAckBusyId(alarmId);
    try {
      await acknowledgeAlarm(alarmId);
    } catch (error) {
      console.error('Failed to acknowledge alarm:', error);
    } finally {
      setAckBusyId(null);
      loadData();
    }
  }

  if (!hasHydrated) {
    return (
      <MainLayout>
        <div className="flex items-center justify-center h-full min-h-[60vh]">
          <div className="w-8 h-8 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
        </div>
      </MainLayout>
    );
  }
  if (!isAuthenticated) return null;

  if (loading) {
    return (
      <MainLayout>
        <div className="flex items-center justify-center h-full min-h-[60vh]">
          <div className="flex flex-col items-center gap-3">
            <div className="w-8 h-8 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
            <span className="label-caps text-text-muted">{t.loadingTelemetry}</span>
          </div>
        </div>
      </MainLayout>
    );
  }

  // `alarms` di sini adalah set AKTIF penuh (active_only, limit 500), jadi
  // hitungan ini sejalan dengan KPI backend (status != closed). Sebelumnya
  // ini dihitung dari 100 baris terbaru saja (fix1).
  const activeAlarms = alarms.filter((a) => a.status !== 'closed');
  const unackedCount = activeAlarms.filter((a) => !a.acknowledged_at).length;
  const alarmWarningCount = kpi ? kpi.active_alarms - kpi.critical_alarms : 0;
  // ONU sinyal lemah (Rx < -25 dBm) = warning + critical + very_critical;
  // kritis (< -27 dBm) = critical + very_critical.
  const weakCount = opticalSummary
    ? opticalSummary.warning + opticalSummary.critical + opticalSummary.very_critical
    : 0;
  const critWeakCount = opticalSummary ? opticalSummary.critical + opticalSummary.very_critical : 0;

  // Opsi area untuk pills toolbar — dari grup asli di API, bukan hardcode.
  const areaOptions = [OLT_GROUP_ALL, ...groupSummaries.map((g) => g.group)];

  return (
    <MainLayout>
      {/* Tema terang (scope .dash-light) — bleed ke tepi main area. */}
      <div className="dash-light -m-4 min-h-full bg-slate-100 p-4 lg:-m-6 lg:p-6">
        <div className="mx-auto max-w-[1440px] space-y-4">
          {/* Toolbar dashboard (bukan header kedua): logo + judul, pills area,
              status polling 60 dtk, terakhir diperbarui, tombol Muat Ulang. */}
          <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
              <div className="flex min-w-0 items-center gap-3">
                {brand.logoUrl ? (
                  <img
                    src={brand.logoUrl}
                    alt={brand.appName}
                    className="h-9 w-9 flex-shrink-0 rounded-lg object-contain"
                  />
                ) : (
                  <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg bg-navy-800 text-sm font-bold text-white">
                    {brand.appName.slice(0, 1)}
                  </span>
                )}
                <div className="min-w-0">
                  <h1 className="truncate text-base font-bold text-navy-800">{t.dashboardTitle}</h1>
                  <p className="truncate text-xs text-slate-500">{t.dashboardSubtitle}</p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t.groupScopeLabel}>
                {areaOptions.map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => setGroup(g)}
                    aria-pressed={group === g}
                    className={
                      group === g
                        ? 'rounded-full bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white'
                        : 'rounded-full bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-600 transition-colors hover:bg-slate-200'
                    }
                  >
                    {g === OLT_GROUP_ALL ? t.groupAllAreas : g}
                  </button>
                ))}
              </div>

              <div className="ml-auto flex flex-wrap items-center gap-2">
                <span className="flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 font-mono text-[0.6875rem] font-semibold text-emerald-700">
                  <span aria-hidden="true" className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />
                  {t.toolbarPolling}
                </span>
                {lastUpdated && (
                  <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 font-mono text-[0.6875rem] text-slate-600">
                    {t.toolbarLastUpdated}: {lastUpdated.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                  </span>
                )}
                <button
                  type="button"
                  onClick={handleRefresh}
                  disabled={refreshing}
                  className="flex items-center gap-1.5 rounded-lg bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-navy-700 disabled:cursor-wait disabled:opacity-60"
                >
                  <svg
                    className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`}
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                    <polyline points="21 3 21 9 15 9" />
                  </svg>
                  {refreshing ? t.toolbarRefreshing : t.toolbarRefresh}
                </button>
              </div>
            </div>
          </div>

          {/* Kartu ringkasan per grup area */}
          <GroupBreakdown data={groupSummaries} selected={group} onSelect={setGroup} />

          {/* 4 KPI: OLT, ONU, Alarm, ONU sinyal lemah */}
          {kpi && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <KPICard
                title={t.kpiTotalOlt}
                value={`${kpi.online_olt}/${kpi.total_olt}`}
                subtitle={`${kpi.offline_olt} ${t.offline}`}
                status={kpi.offline_olt > 0 ? 'warning' : 'online'}
                accent="#0c3a5b"
                compact
                icon={
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="2" y="2" width="20" height="8" rx="2" /><rect x="2" y="14" width="20" height="8" rx="2" /><circle cx="6" cy="6" r="1" /><circle cx="6" cy="18" r="1" /></svg>
                }
              />
              <KPICard
                title={`ONU ${t.online}`}
                value={kpi.online_onu}
                subtitle={`${kpi.offline_onu} ${t.offline} · ${kpi.unknown_onu ?? 0} ${t.unknown} · ${kpi.optical_health_percent}% ${t.kpiOpticalSubtitle}`}
                status={kpi.offline_onu > 10 ? 'critical' : kpi.offline_onu > 0 ? 'warning' : 'online'}
                accent="#10b981"
                compact
                icon={
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M5 12.55a11 11 0 0114.08 0" /><path d="M1.42 9a16 16 0 0121.16 0" /><path d="M8.53 16.11a6 6 0 016.95 0" /><circle cx="12" cy="20" r="1" /></svg>
                }
              />
              <KPICard
                title={t.kpiActiveAlarms}
                value={kpi.active_alarms}
                subtitle={`${kpi.critical_alarms} ${t.critical} · ${alarmWarningCount} ${t.warning} · ${unackedCount} ${t.kpiAlarmUnacked}`}
                status={kpi.critical_alarms > 0 ? 'critical' : kpi.active_alarms > 0 ? 'warning' : 'online'}
                accent="#e11d48"
                className="border-rose-200"
                compact
                icon={
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" /><line x1="12" y1="9" x2="12" y2="13" /><line x1="12" y1="17" x2="12.01" y2="17" /></svg>
                }
              />
              <KPICard
                title={t.kpiWeakOnu}
                value={weakCount}
                subtitle={`${critWeakCount} ${t.kpiWeakCritical} · ${t.kpiWeakNote}`}
                status={critWeakCount > 0 ? 'critical' : weakCount > 0 ? 'warning' : 'online'}
                accent="#f5a609"
                className="border-amber-300"
                compact
                icon={
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M2 20h.01" /><path d="M7 20v-4" /><path d="M12 20v-8" /><path d="M17 20V8" /><path d="M22 4v16" /></svg>
                }
              />
            </div>
          )}

          {/* Prioritas: tabel alarm terbaru + ONU sinyal terlemah */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <AlarmTable alarms={activeAlarms} onAck={handleAck} ackBusyId={ackBusyId} />
            </div>
            <div className="lg:col-span-5">
              <WorstONUList data={worstONUs} />
            </div>
          </div>

          {/* Grafik: sebaran Rx, status ONU, tren traffic 24 jam */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="lg:col-span-4">
              <RxDistributionChart data={rxDistribution} />
            </div>
            <div className="lg:col-span-3">
              {kpi && (
                <ONUStatusChart online={kpi.online_onu} offline={kpi.offline_onu} unknown={kpi.unknown_onu} />
              )}
            </div>
            <div className="lg:col-span-5">
              <TrafficTrendChart data={trafficHistory} />
            </div>
          </div>

          {/* Peta POP + traffic per OLT + alarm per OLT */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="lg:col-span-4">
              <POPMap olts={olts} groups={groupSummaries} selectedGroup={group} onSelectGroup={setGroup} />
            </div>
            <div className="lg:col-span-4">
              <TrafficPerOLTChart data={olts} />
            </div>
            <div className="lg:col-span-4">
              <AlarmsPerOLTChart data={olts} alarms={activeAlarms} />
            </div>
          </div>

          {/* Tabel armada OLT */}
          <OLTFleetTable data={olts} />
        </div>
      </div>
    </MainLayout>
  );
}
