'use client';

import React, { useEffect, useState } from 'react';
import { MainLayout } from '@/components/layout/MainLayout';
import { KPICard } from '@/components/dashboard/KPICard';
import { RxDistributionChart } from '@/components/dashboard/RxDistributionChart';
import { ONUStatusChart } from '@/components/dashboard/ONUStatusChart';
import { ThroughputStemChart } from '@/components/dashboard/ThroughputStemChart';
import { TrafficPerOLTChart } from '@/components/dashboard/TrafficPerOLTChart';
import { TrafficTrendChart } from '@/components/dashboard/TrafficTrendChart';
import { POPMap } from '@/components/dashboard/POPMap';
import { AlertsShield } from '@/components/dashboard/AlertsShield';
import { AlarmsPerOLTChart } from '@/components/dashboard/AlarmsPerOLTChart';
import { OLTFleetTable } from '@/components/dashboard/OLTFleetTable';
import { AlarmFeed } from '@/components/dashboard/AlarmFeed';
import { WorstONUList } from '@/components/dashboard/WorstONUList';
import { GroupScopeSelect } from '@/components/dashboard/GroupScopeSelect';
import { GroupBreakdown } from '@/components/dashboard/GroupBreakdown';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import { useBranding } from '@/lib/branding';
import { formatTraffic, formatDbm } from '@/lib/utils';
import { useRouter } from 'next/navigation';
import {
  fetchKPI, fetchOpticalSummary, fetchRxDistribution,
  fetchWorstONUs, fetchOLTList, fetchAlarms, fetchTrafficHistory,
  fetchGroupSummaries,
} from '@/lib/api';
import { OLT_GROUP_ALL } from '@/lib/mock-data';
import type {
  KPI, OpticalSummary, RxDistribution, WorstONU, OLTSummary, Alarm, TrafficHistoryPoint,
  OLTGroupSummary,
} from '@/lib/mock-data';

export default function DashboardPage() {
  const { isAuthenticated, hasHydrated, hydrate } = useAuthStore();
  const { t } = useTranslation();
  // White-label: nama perusahaan di badge LIVE dari /api/branding.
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

  useEffect(() => {
    hydrate();
  }, [hydrate]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) {
      router.push('/login');
      return;
    }

    let cancelled = false;

    async function loadData() {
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
        // Scope bisa berubah lagi sebelum fetch selesai; buang hasil basi
        // supaya data grup lama tidak menimpa pilihan terbaru.
        if (cancelled) return;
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
        if (!cancelled) setLoading(false);
      }
    }

    loadData();
    // Auto-refresh tiap 60 detik (sama dengan siklus polling backend) supaya
    // angka di layar tidak basi sementara DB terus berubah.
    const timer = setInterval(loadData, 60000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [isAuthenticated, hasHydrated, router, group]);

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

  // Sparkline series: hourly fleet totals (live traffic history).
  const spark = trafficHistory.map((d) => d.total_gbps);
  // `alarms` di sini adalah set AKTIF penuh (active_only, limit 500), jadi
  // hitungan ini sejalan dengan KPI backend (status != closed). Sebelumnya
  // ini dihitung dari 100 baris terbaru saja (fix1).
  const activeAlarms = alarms.filter((a) => a.status !== 'closed');
  const sev1Count = kpi ? kpi.critical_alarms : activeAlarms.filter((a) => a.severity === 'critical').length;
  const unackedCount = activeAlarms.filter((a) => !a.acknowledged_at).length;
  const measuredOnu = opticalSummary
    ? opticalSummary.normal + opticalSummary.warning + opticalSummary.critical + opticalSummary.very_critical
    : 0;
  const alarmWarningCount = kpi ? kpi.active_alarms - kpi.critical_alarms : 0;
  // Baris mini-stat per grup untuk kartu KPI (data sudah ada di halaman).
  const groupOltDetails = groupSummaries.map((g) => ({ label: g.group, value: `${g.online_olt}/${g.total_olt} OLT` }));
  const groupOnuDetails = groupSummaries.map((g) => ({ label: g.group, value: `${g.online_onu}/${g.total_onu} ONU` }));
  const groupTrafficDetails = groupSummaries.map((g) => ({ label: g.group, value: formatTraffic(g.traffic_in_mbps + g.traffic_out_mbps) }));

  return (
    <MainLayout>
      <div className="space-y-5 sm:space-y-7">
        {/* Page header */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h1 className="page-title">{t.dashboardTitle}</h1>
            <p className="page-subtitle">{t.dashboardSubtitle}</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <GroupScopeSelect
              value={group}
              groups={groupSummaries.map((g) => g.group)}
              onChange={setGroup}
              deviceCount={olts.length}
            />
            <div className="flex flex-shrink-0 items-center gap-2" role="status">
              <span className="flex items-center gap-2 rounded-full border border-border bg-surface-2 px-3 py-1 font-mono text-[0.6875rem] font-medium tracking-wide text-text-secondary">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-noc-emerald animate-pulse" />
                <span>{t.live} NOC {brand.companyName}</span>
              </span>
              {lastUpdated && (
                <span className="rounded-full border border-border bg-surface-2 px-3 py-1 font-mono text-[0.6875rem] font-medium tracking-wide text-text-secondary">
                  Data per {lastUpdated.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Ringkasan per grup site */}
        <GroupBreakdown data={groupSummaries} selected={group} onSelect={setGroup} />

        {/* KPI Cards: 4 utama. Sparkline hanya di kartu Trafik; kartu OLT / ONU / Alarm tanpa sparkline. ONU Offline & Kesehatan Optik
            jadi sub-text di kartu ONU Online, bukan kartu sendiri. */}
        {kpi && (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <KPICard
              title={t.kpiTotalOlt}
              value={`${kpi.online_olt}/${kpi.total_olt}`}
              subtitle={`${kpi.offline_olt} ${t.offline}`}
              status={kpi.offline_olt > 0 ? 'warning' : 'online'}
              details={groupOltDetails}
              icon={
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="2" y="2" width="20" height="8" rx="2" /><rect x="2" y="14" width="20" height="8" rx="2" /><circle cx="6" cy="6" r="1" /><circle cx="6" cy="18" r="1" /></svg>
              }
            />
            <KPICard
              title={`ONU ${t.online}`}
              value={kpi.online_onu}
              subtitle={`${kpi.offline_onu} ${t.offline} · ${kpi.unknown_onu ?? 0} ${t.unknown} · ${kpi.total_onu} total · ${kpi.optical_health_percent}% ${t.kpiOpticalSubtitle}`}
              status={kpi.offline_onu > 10 ? 'critical' : kpi.offline_onu > 0 ? 'warning' : 'online'}
              details={groupOnuDetails}
              icon={
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M5 12.55a11 11 0 0114.08 0" /><path d="M1.42 9a16 16 0 0121.16 0" /><path d="M8.53 16.11a6 6 0 016.95 0" /><circle cx="12" cy="20" r="1" /></svg>
              }
            />
            <KPICard
              title={t.kpiTotalTraffic}
              value={formatTraffic(kpi.total_traffic_mbps)}
              subtitle={`↓ ${formatTraffic(kpi.total_traffic_in_mbps)} | ↑ ${formatTraffic(kpi.total_traffic_out_mbps)}`}
              status="online"
              details={groupTrafficDetails}
              spark={spark}
              sparkColor="var(--color-noc-cyan)"
              icon={
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <polyline points="23 6 13.5 15.5 8.5 10.5 1 18" />
                  <polyline points="17 6 23 6 23 12" />
                </svg>
              }
            />
            <KPICard
              title={t.kpiActiveAlarms}
              value={kpi.active_alarms}
              subtitle={`${kpi.critical_alarms} ${t.critical}`}
              status={kpi.critical_alarms > 0 ? 'critical' : kpi.active_alarms > 0 ? 'warning' : 'online'}
              details={[
                { label: 'Kritis', value: String(kpi.critical_alarms), tone: 'critical' },
                { label: 'Peringatan', value: String(alarmWarningCount), tone: 'warning' },
                { label: 'Belum di-ACK', value: String(unackedCount) },
              ]}
              icon={
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" /><line x1="12" y1="9" x2="12" y2="13" /><line x1="12" y1="17" x2="12.01" y2="17" /></svg>
              }
            />
          </div>
        )}

        {/* Disconnect alert: LOS aktif langsung di dashboard utama. */}
        {alarms.filter(a => a.type === 'los' && a.status !== 'closed').length > 0 && (
          <div className="noc-card border border-noc-rose/30 bg-noc-rose/[0.05] overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-noc-rose/20">
              <div className="flex items-center gap-2">
                <div className="beacon beacon-critical" />
                <h3 className="section-title text-noc-rose">ONU Disconnect / LOS</h3>
                <span className="rounded-full bg-noc-rose/15 px-2 py-0.5 font-mono text-[0.65rem] text-noc-rose">
                  {alarms.filter(a => a.type === 'los' && a.status !== 'closed').length} aktif
                </span>
              </div>
              <a href="/alarms?type=los&active_only=true" className="font-mono text-[0.65rem] text-noc-cyan hover:underline">Lihat alarm →</a>
            </div>
            <div className="grid gap-2 p-3 sm:grid-cols-2 lg:grid-cols-3">
              {alarms.filter(a => a.type === 'los' && a.status !== 'closed').slice(0, 6).map(alarm => (
                <div key={alarm.id} className="rounded border border-border bg-surface-2 px-3 py-2">
                  <div className="break-words whitespace-normal text-xs font-semibold text-text-primary">{alarm.onu_name || alarm.onu_serial || 'ONU unknown'}</div>
                  <div className="mt-1 truncate font-mono text-[0.65rem] text-text-muted">{alarm.olt_name} · PON {alarm.pon_label || '—'}</div>
                  {alarm.onu_name && alarm.onu_serial && <div className="mt-0.5 truncate font-mono text-[0.6rem] text-text-muted">{alarm.onu_serial}</div>}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* SOC layout — 5 BARIS BERPASANGAN (bukan 2 kolom bebas):
            Setiap baris berisi 1 kartu kiri (7/12) + 1 kartu kanan (5/12)
            dalam grid 12 kolom yang sama, jadi tinggi baris = max(kedua
            sel) dan kedua "kolom" SELALU berakhir di garis bawah yang
            sama — by construction, bukan dari jumlah estimasi tinggi.
            Dua ronde sebelumnya gagal karena tinggi kolom dihitung dari
            perkiraan (list yang tingginya ikut data hidup): ronde 1
            menyisakan gap ~204px di kiri, ronde 2 (AlarmFeed fill)
            malah membalik jadi gap ~425px di kanan — max-content dari
            list scrollable tetap dihitung penuh oleh grid row auto.
            Di sini kedua list panjang punya max-height TETAP (AlarmFeed
            571px ≈ 5-6 item, Alarm/OLT 282px ≈ 8 baris) sehingga
            kontribusi max-content mereka terbatas, dan kartu di dalam
            sel (.soc-cell > *) mengisi penuh tinggi baris — sisa
            selisih (maks ~29px) tinggal di DALAM kartu yang lebih
            pendek sebagai ruang bawah, bukan celah kosong di halaman. */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Baris 1: Trafik per OLT (404) | Peta POP (422) */}
          <div className="soc-cell min-w-0 xl:col-span-7">
            <TrafficPerOLTChart data={olts} />
          </div>
          <div className="soc-cell min-w-0 xl:col-span-5">
            <POPMap olts={olts} groups={groupSummaries} selectedGroup={group} onSelectGroup={setGroup} />
          </div>
          {/* Baris 2: Throughput Total (324) | Alerts (~295) */}
          <div className="soc-cell min-w-0 xl:col-span-7">
            <ThroughputStemChart data={trafficHistory} />
          </div>
          <div className="soc-cell min-w-0 xl:col-span-5">
            {kpi && (
              <AlertsShield
                onlineOnu={kpi.online_onu}
                totalOnu={kpi.total_onu}
                measuredOnu={measuredOnu}
                sev1Count={sev1Count}
                activeAlarms={kpi.active_alarms}
                unackedCount={unackedCount}
              />
            )}
          </div>
          {/* Baris 3: Tren Trafik (324) | ONU Sinyal Terlemah top-7 (306) */}
          <div className="soc-cell min-w-0 xl:col-span-7">
            <TrafficTrendChart data={trafficHistory} />
          </div>
          <div className="soc-cell min-w-0 xl:col-span-5">
            {worstONUs.length > 0 && (
              <div className="chart-card flex flex-col p-4">
                <h3 className="section-title">ONU Sinyal Terlemah</h3>
                <ul className="mt-2 flex min-h-0 flex-1 flex-col justify-between list-none">
                  {worstONUs.slice(0, 7).map((onu) => (
                    <li key={onu.id} className="flex items-center justify-between gap-3">
                      <p className="section-subtitle truncate font-mono">
                        {/* Polish #9: OLT + PON dipisah span eksplisit — jangan
                            gabung satu string, "PWRJPON0/2" menempel tanpa spasi. */}
                        <span>{onu.name || onu.serial_number}</span>
                        {' · '}
                        <span>{onu.olt_name}</span>
                        {' · '}
                        <span className="whitespace-nowrap">PON {onu.pon_label}</span>
                      </p>
                      <span className="flex-shrink-0 font-mono text-lg font-bold text-noc-rose tabular-nums">
                        {formatDbm(onu.rx_power)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
          {/* Baris 4: Sebaran Daya Optik (344) | Alarm per OLT (366) */}
          <div className="soc-cell min-w-0 xl:col-span-7">
            <RxDistributionChart data={rxDistribution} />
          </div>
          <div className="soc-cell min-w-0 xl:col-span-5">
            <AlarmsPerOLTChart data={olts} />
          </div>
          {/* Baris 5: Alarm Masuk LIVE (618) | Kesehatan Optik ONU (618) */}
          <div className="soc-cell min-w-0 xl:col-span-7">
            <AlarmFeed data={alarms} />
          </div>
          <div className="soc-cell min-w-0 xl:col-span-5">
            {opticalSummary && <ONUStatusChart data={opticalSummary} rxDistribution={rxDistribution} />}
          </div>
        </div>

        {/* Status Armada OLT Table */}
        <OLTFleetTable data={olts} />

        {/* Worst ONU full-width: AlarmFeed sudah pindah ke kolom kiri
            grid SOC di atas. */}
        <WorstONUList data={worstONUs} />
      </div>
    </MainLayout>
  );
}
