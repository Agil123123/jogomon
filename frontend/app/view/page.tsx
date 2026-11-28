'use client';

/**
 * Wallboard (view mode) — JOGO-MON
 *
 * Layar pantau untuk TV NOC. Beda filosofi dari /dashboard:
 *   - Read-only. Tidak ada filter, tombol aksi, tooltip, atau hover state —
 *     tidak ada yang megang mouse di depan TV.
 *   - Satu layar, tanpa scroll. Grid `.wallboard` bagi tinggi viewport, jadi
 *     tiap panel harus meng-cap jumlah baris yang dirender sendiri.
 *   - Angka besar, mono, tabular. Dibaca dari jarak 3+ meter.
 *   - Auto refresh sendiri (REFRESH_MS); operator tidak menekan apa pun.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
    Area, AreaChart, CartesianGrid, ResponsiveContainer, XAxis, YAxis,
} from 'recharts';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import {
    fetchAlarms, fetchKPI, fetchOLTList, fetchOpticalSummary,
    fetchTrafficHistory, fetchWorstONUs,
} from '@/lib/api';
import type {
    Alarm, KPI, OLTSummary, OpticalSummary, TrafficHistoryPoint, WorstONU,
} from '@/lib/mock-data';
import { cn, formatDbm, formatTemp, formatTraffic, getRxColor, disconnectReasonLabel } from '@/lib/utils';

const REFRESH_MS = 15_000;

/** Panel punya tinggi tetap, jadi tiap list di-cap keras. Alarm diringkas
 *  jadi baris "+N" (lebih jujur daripada baris ke-9 kepotong separuh);
 *  armada OLT dirotasi per halaman tiap FLEET_ROTATE_MS supaya semua OLT
 *  kebagian tampil. */
const FLEET_ROWS = 7;
/** Rotasi halaman armada wallboard: 18 OLT tidak muat 7 baris, jadi panel
 *  STATUS OLT ganti halaman tiap 10 detik supaya semua OLT kebagian tampil.
 *  Tanpa animasi — ganti halaman langsung, aman untuk TV. */
const FLEET_ROTATE_MS = 10_000;
const ALARM_ROWS = 6;
const TICKER_ITEMS = 12;

/** Popup ONU terputus (mode TV): tampil 20 detik, cukup dibaca dari 3+ meter.
 *  Kedatangan baru saat popup tampil MENGGANTI isi (tampilkan yang terbaru)
 *  dan mengulang timer; penghitung burst memberitahu ada berapa ONU lain yang
 *  ikut terputus selama popup ini tampil. Tanpa animasi berkedip — TV. */
const POPUP_AUTO_DISMISS_MS = 20_000;

/** Tema wallboard — 5 palet (Gelap, Terang, Hitam, Biru, Hijau). Disimpan
 *  di localStorage, diterapkan ke <html data-theme> supaya semua variabel
 *  warna di globals.css ikut ganti (kartu, banner, chart, body). */
type WallTheme = 'dark' | 'light' | 'black' | 'blue' | 'green';
const WALL_THEME_KEY = 'jogomon-wall-theme';
const WALL_THEMES: { id: WallTheme; label: string; swatch: string }[] = [
    { id: 'dark', label: 'Gelap', swatch: '#0A1622' },
    { id: 'light', label: 'Terang', swatch: '#eef1f4' },
    { id: 'black', label: 'Hitam', swatch: '#000000' },
    { id: 'blue', label: 'Biru', swatch: '#081226' },
    { id: 'green', label: 'Hijau', swatch: '#07130d' },
];

/** Bentuk alarm live dari WebSocket (`event: 'alarm'`, lihat `_alarm_payload`
 *  di backend) — dipakai juga untuk normalisasi hasil poll `fetchAlarms`. */
type LiveAlarmEvent = {
    alarm_id?: string;
    severity?: string;
    status?: string;
    type?: string;
    message?: string;
    onu_name?: string | null;
    onu_serial?: string | null;
    olt_name?: string | null;
    pon_label?: string | null;
    rx_power?: number | null;
    disconnect_reason?: string | null;
};

/** Satu popup ONU terputus yang tampil di layar TV. `at` = jam tampil
 *  (WS tidak membawa created_at, jadi pakai jam terima; dari poll pakai
 *  created_at alarm). */
type WallPopupAlarm = {
    key: string;
    onuName: string;
    onuSerial: string | null;
    oltName: string;
    ponLabel: string | null;
    reason: string | null;
    rxPower: number | null;
    at: string;
};

function toWallPopupAlarm(
    source: LiveAlarmEvent & { id?: string; created_at?: string },
    atFallback: string,
): WallPopupAlarm {
    const onuName = source.onu_name || source.onu_serial || 'ONU tidak dikenal';
    return {
        key: `${source.alarm_id || source.id || onuName}-${Date.now()}`,
        onuName,
        onuSerial: source.onu_serial ?? null,
        oltName: source.olt_name || 'OLT',
        ponLabel: source.pon_label ?? null,
        reason: source.disconnect_reason ?? null,
        rxPower: source.rx_power ?? null,
        at: source.created_at
            ? new Date(source.created_at).toLocaleTimeString('id-ID', { hour12: false })
            : atFallback,
    };
}

type TileStatus = 'online' | 'warning' | 'critical' | 'muted';

const TILE_CLASS: Record<TileStatus, string> = {
    online: 'wall-online',
    warning: 'wall-warning',
    critical: 'wall-critical',
    muted: 'wall-muted',
};

 /** Nama OLT dipendekkan untuk baris alarm wallboard ("OLT DIST JL PEMUDA"
 *  → "JL PEMUDA") supaya tidak terpotong jadi "OLT DIST JL PEMUDA · 0/…".
 *  Nama lengkap tetap ada di title (tooltip). */
function shortOltName(name: string): string {
    return name.replace(/^OLT[\s-]+(?:DIST[\s-]+)?/i, '').trim() || name;
}

function Tile({
    label, value, sub, status = 'online', subWrap = false,
}: {
    label: string;
    value: string | number;
    sub?: string;
    status?: TileStatus;
    /** Sub panjang (mis. rincian ONU) boleh bungkus 2 baris, bukan terpotong. */
    subWrap?: boolean;
}) {
    return (
        <div className={cn('wall-tile', TILE_CLASS[status])}>
            <span className="wall-label">{label}</span>
            <span className="wall-value">{value}</span>
            {sub && <span className={cn('wall-sub', subWrap && 'wall-sub-wrap')}>{sub}</span>}
        </div>
    );
}

function Panel({
    title, meta, children,
}: {
    title: string;
    meta?: React.ReactNode;
    children: React.ReactNode;
}) {
    return (
        <section className="wall-panel">
            <header className="wall-panel-head">
                <h2 className="wall-label">{title}</h2>
                {meta && <span className="wall-sub">{meta}</span>}
            </header>
            <div className="wall-panel-body">{children}</div>
        </section>
    );
}

export default function WallboardPage() {
    const { isAuthenticated, hydrate, token } = useAuthStore();
    const { t } = useTranslation();
    const router = useRouter();

    const [kpi, setKpi] = useState<KPI | null>(null);
    const [optical, setOptical] = useState<OpticalSummary | null>(null);
    const [olts, setOlts] = useState<OLTSummary[]>([]);
    const [alarms, setAlarms] = useState<Alarm[]>([]);
    const [worst, setWorst] = useState<WorstONU[]>([]);
    const [traffic, setTraffic] = useState<TrafficHistoryPoint[]>([]);
    const [loading, setLoading] = useState(true);
    const [updatedAt, setUpdatedAt] = useState<string>('');
    const [isFullscreen, setIsFullscreen] = useState(false);
    const [fullscreenError, setFullscreenError] = useState(false);
    /** Halaman armada yang sedang tampil (0-based). Dipertahankan saat
     *  refresh data 15 detik — hanya di-clamp kalau jumlah halaman menyusut. */
    const [fleetPage, setFleetPage] = useState(0);

    /** Popup ONU terputus: satu popup tampil (yang terbaru), `popupCount` =
     *  jumlah ONU berbeda yang terputus sejak popup ini muncul. `seenAlarmIds`
     *  men-dedup: satu alarm_id hanya popup sekali (update WS yang sama tidak
     *  memunculkan popup lagi). `baselineDone` menandai poll pertama sudah
     *  mencatat LOS aktif yang sudah ada — popup hanya untuk disconnect BARU
     *  setelah halaman dibuka, bukan untuk alarm lama. */
    const [popup, setPopup] = useState<WallPopupAlarm | null>(null);
    const [popupCount, setPopupCount] = useState(0);
    const seenAlarmIds = useRef<Set<string>>(new Set());
    const baselineDoneRef = useRef(false);
    const popupTimerRef = useRef<number | null>(null);

    /** Tema wallboard: baca simpanan, terapkan ke <html>. Default Gelap. */
    const [theme, setTheme] = useState<WallTheme>('dark');
    useEffect(() => {
        try {
            const saved = window.localStorage.getItem(WALL_THEME_KEY);
            if (saved === 'dark' || saved === 'light' || saved === 'black' || saved === 'blue' || saved === 'green') {
                setTheme(saved);
                document.documentElement.dataset.theme = saved;
            }
        } catch {
            /* localStorage tidak tersedia — tetap Gelap. */
        }
    }, []);
    const applyTheme = useCallback((id: WallTheme) => {
        setTheme(id);
        document.documentElement.dataset.theme = id;
        try {
            window.localStorage.setItem(WALL_THEME_KEY, id);
        } catch {
            /* abaikan — tema tetap diterapkan untuk sesi ini. */
        }
    }, []);

    useEffect(() => {
        hydrate();
    }, [hydrate]);

    /** Tutup popup (timer habis / tombol ×). Bersihkan juga penghitung burst. */
    const dismissPopup = useCallback(() => {
        if (popupTimerRef.current !== null) {
            window.clearTimeout(popupTimerRef.current);
            popupTimerRef.current = null;
        }
        setPopup(null);
        setPopupCount(0);
    }, []);

    /** Tampilkan popup untuk SATU disconnect baru. `alarmId` dipakai dedup:
     *  alarm yang sama (update WS / poll berikutnya) tidak popup lagi.
     *  Kalau popup sedang tampil, ganti isinya dengan yang terbaru, naikkan
     *  penghitung burst, dan ulang timer 20 detik. */
    const showDisconnectPopup = useCallback((alarmId: string, item: WallPopupAlarm) => {
        if (seenAlarmIds.current.has(alarmId)) return;
        seenAlarmIds.current.add(alarmId);
        setPopup(item);
        setPopupCount((n) => (n === 0 ? 1 : n + 1));
        if (popupTimerRef.current !== null) {
            window.clearTimeout(popupTimerRef.current);
        }
        popupTimerRef.current = window.setTimeout(() => {
            setPopup(null);
            setPopupCount(0);
            popupTimerRef.current = null;
        }, POPUP_AUTO_DISMISS_MS);
    }, []);

    const load = useCallback(async () => {
        try {
            const [k, os, o, a, w, th] = await Promise.all([
                fetchKPI(),
                fetchOpticalSummary(),
                fetchOLTList(),
                // Set aktif penuh (<=500) seperti dashboard — tanpa ini
                // limit default backend 100 memotong hitungan alarm aktif.
                fetchAlarms({ active_only: true, limit: 500 }),
                fetchWorstONUs(TICKER_ITEMS),
                fetchTrafficHistory(),
            ]);
            setKpi(k);
            setOptical(os);
            setOlts(o);
            setAlarms(a);
            setWorst(w);
            setTraffic(th);
            // Jam dirender client-only supaya tidak mismatch saat hydrate
            setUpdatedAt(new Date().toLocaleTimeString('id-ID', { hour12: false }));
            /** Jaring pengaman kalau WebSocket sempat putus: deteksi LOS baru
             *  dari hasil poll 15 detik. Poll pertama hanya mencatat baseline
             *  (LOS aktif yang sudah ada sebelum halaman dibuka tidak popup). */
            const freshLos = a.filter((al) => al.type === 'los' && al.status !== 'closed');
            if (!baselineDoneRef.current) {
                freshLos.forEach((al) => seenAlarmIds.current.add(al.id));
                baselineDoneRef.current = true;
            } else {
                const now = new Date().toLocaleTimeString('id-ID', { hour12: false });
                freshLos.forEach((al) => {
                    if (seenAlarmIds.current.has(al.id)) return;
                    showDisconnectPopup(al.id, toWallPopupAlarm(
                        {
                            alarm_id: al.id,
                            type: al.type,
                            status: al.status,
                            onu_name: al.onu_name ?? null,
                            onu_serial: al.onu_serial ?? null,
                            olt_name: al.olt_name,
                            pon_label: al.pon_label ?? null,
                            rx_power: al.rx_power,
                            disconnect_reason: al.disconnect_reason ?? null,
                            created_at: al.created_at,
                        },
                        now,
                    ));
                });
            }
        } catch (error) {
            console.error('Wallboard refresh failed:', error);
        } finally {
            setLoading(false);
        }
    }, [showDisconnectPopup]);

    useEffect(() => {
        if (!isAuthenticated) {
            router.push('/login');
            return;
        }
        load();
        const id = setInterval(load, REFRESH_MS);
        return () => clearInterval(id);
    }, [isAuthenticated, router, load]);

    /** WebSocket live: popup real-time saat ONU terputus (backend broadcast
     *  `event: 'alarm'` tiap alarm LOS baru naik). /view standalone — tidak
     *  pakai MainLayout — jadi buka koneksi sendiri, pola yang sama dengan
     *  toast MainLayout. Hanya `type === 'los'` (ONU disconnect); alarm OLT
     *  unreachable / high-attenuation tidak popup. */
    useEffect(() => {
        if (!isAuthenticated || !token || typeof window === 'undefined') return;
        const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const ws = new WebSocket(`${wsProtocol}//${window.location.host}/ws?token=${token}`);
        ws.onmessage = (event) => {
            try {
                const envelope = JSON.parse(event.data) as { event?: string; data?: LiveAlarmEvent };
                const data = envelope.data;
                if (envelope.event !== 'alarm' || !data) return;
                if (data.type !== 'los' || data.status === 'closed') return;
                const alarmId = data.alarm_id;
                if (!alarmId) return;
                showDisconnectPopup(
                    alarmId,
                    toWallPopupAlarm(data, new Date().toLocaleTimeString('id-ID', { hour12: false })),
                );
            } catch { /* ignore malformed WS frames */ }
        };
        return () => ws.close();
    }, [isAuthenticated, token, showDisconnectPopup]);

    // Bersihkan timer popup saat halaman ditinggal.
    useEffect(() => {
        return () => {
            if (popupTimerRef.current !== null) {
                window.clearTimeout(popupTimerRef.current);
                popupTimerRef.current = null;
            }
        };
    }, []);

    // Fullscreen state disinkronkan dari event, bukan dari klik: user bisa
    // keluar pakai Esc / F11 tanpa lewat tombol kita.
    useEffect(() => {
        const sync = () => {
            const on = Boolean(document.fullscreenElement);
            setIsFullscreen(on);
            if (on) setFullscreenError(false);
        };
        document.addEventListener('fullscreenchange', sync);
        return () => document.removeEventListener('fullscreenchange', sync);
    }, []);

    const toggleFullscreen = useCallback(() => {
        if (document.fullscreenElement) {
            void document.exitFullscreen();
            return;
        }
        setFullscreenError(false);
        // Gagal (mis. browser policy / bukan user gesture) harus kelihatan,
        // bukan ditelan diam-diam: sebelumnya tombol tampak tidak bereaksi.
        void document.documentElement.requestFullscreen().catch(() => {
            setFullscreenError(true);
        });
    }, []);

    /** Urutan armada STABIL: offline dulu, lalu urut nama. Sengaja TIDAK
     *  diurutkan pakai jumlah alarm / Rx lemah — angka itu berubah tiap
     *  refresh 15 detik dan bikin baris loncat-loncat di TV. Baris hanya
     *  pindah kalau status OLT-nya sendiri berubah (mis. jadi offline). */
    const fleet = useMemo(() => {
        const rank = (o: OLTSummary) => (o.status === 'offline' ? 0 : o.status === 'unknown' ? 1 : 2);
        return [...olts].sort((a, b) =>
            rank(a) - rank(b) || a.name.localeCompare(b.name)
        );
    }, [olts]);

    /** Jumlah halaman armada + rotasi otomatis. Satu halaman = statis,
     *  tanpa timer. Timer di-restart kalau jumlah halaman berubah (jarang:
     *  OLT bertambah/berkurang). */
    const fleetPages = Math.max(1, Math.ceil(fleet.length / FLEET_ROWS));
    const fleetPageClamped = Math.min(fleetPage, fleetPages - 1);

    useEffect(() => {
        setFleetPage((p) => Math.min(p, fleetPages - 1));
    }, [fleetPages]);

    useEffect(() => {
        if (fleetPages <= 1) return;
        const id = setInterval(() => {
            setFleetPage((p) => (p + 1) % fleetPages);
        }, FLEET_ROTATE_MS);
        return () => clearInterval(id);
    }, [fleetPages]);

    const openAlarms = useMemo(() => {
        const sev = { critical: 0, warning: 1, info: 2 } as const;
        return alarms
            .filter((a) => a.status !== 'closed')
            .sort((a, b) =>
                sev[a.severity] - sev[b.severity] ||
                new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
            );
    }, [alarms]);

    /** Donut komposisi optik dirakit jadi conic-gradient, bukan chart:
     *  tidak butuh sumbu, tooltip, atau legend interaktif. */
    const opticalSlices = useMemo(() => {
        if (!optical) return { stops: '', rows: [], total: 0 };
        const rows = [
            { key: 'normal', label: t.normal, value: optical.normal },
            { key: 'warning', label: t.warning, value: optical.warning },
            { key: 'critical', label: t.critical, value: optical.critical },
            { key: 'very_critical', label: t.veryCritical, value: optical.very_critical },
        ].map((r) => ({ ...r, color: getRxColor(r.key) }));

        const total = rows.reduce((s, r) => s + r.value, 0);
        let acc = 0;
        const stops = rows
            .map((r) => {
                const from = total ? (acc / total) * 100 : 0;
                acc += r.value;
                const to = total ? (acc / total) * 100 : 0;
                return `${r.color} ${from}% ${to}%`;
            })
            .join(', ');

        return { stops, rows, total };
    }, [optical, t]);

    if (!isAuthenticated) return null;

    if (loading) {
        return (
            <main className="grid min-h-dvh place-items-center bg-transparent relative">
                <div className="flex flex-col items-center gap-3">
                    <div className="h-8 w-8 animate-spin rounded-full border-2 border-noc-cyan/30 border-t-noc-cyan" />
                    <span className="label-caps text-text-muted">{t.loadingTelemetry}</span>
                </div>
            </main>
        );
    }

    const healthy = optical
        ? Math.round((optical.normal / Math.max(opticalSlices.total, 1)) * 100)
        : 0;

    return (
        <>
        <main className="wallboard bg-transparent relative" aria-label={t.wallboardTitle}>
            {/* Earth-from-space layer — same as dashboard (MainLayout). /view is standalone, so it renders its own copy. */}
            {/* Header: identitas layar + chrome minimal. Chrome sengaja kecil dan
          mono supaya tidak ikut terbaca dari jauh. */}
            <header className="flex items-center justify-between gap-4">
                <div className="flex min-w-0 items-center gap-3">
                    <span
                        aria-hidden="true"
                        className="h-2.5 w-2.5 flex-shrink-0 animate-pulse rounded-full bg-noc-emerald"
                    />
                    <h1 className="truncate font-mono text-[clamp(0.8rem,1.3vw,1.35rem)] font-bold tracking-[0.18em] text-text-primary">
                        {t.brandTitle} · {t.wallboardTitle}
                    </h1>
                    <span className="wall-sub hidden sm:inline">
                        {t.wallDataAsOf} {updatedAt}
                    </span>
                </div>

                <div className="flex flex-shrink-0 items-center gap-2">
                    <div className="flex items-center gap-1.5" role="group" aria-label="Tema wallboard">
                        <span className="wall-sub">Tema</span>
                        {WALL_THEMES.map((th) => (
                            <button
                                key={th.id}
                                type="button"
                                onClick={() => applyTheme(th.id)}
                                className="wall-theme-dot"
                                style={{ background: th.swatch }}
                                title={th.label}
                                aria-label={`Tema ${th.label}`}
                                aria-pressed={theme === th.id}
                                data-active={theme === th.id}
                            />
                        ))}
                    </div>
                    <button type="button" className="wall-control" onClick={toggleFullscreen}>
                        {isFullscreen ? t.wallFullscreenExit : t.wallFullscreen}
                    </button>
                    {fullscreenError && (
                        <span className="wall-sub text-noc-amber">{t.wallFullscreenBlocked}</span>
                    )}
                    <Link href="/" className="wall-control">
                        {t.wallExit}
                    </Link>
                </div>
            </header>

            {/* KPI band */}
            {kpi && (
                <div className="grid grid-cols-3 gap-[0.7rem] lg:grid-cols-6">
                    <Tile
                        label={t.kpiTotalOlt}
                        value={`${kpi.online_olt}/${kpi.total_olt}`}
                        sub={`${kpi.offline_olt} ${t.offline}`}
                        status={kpi.offline_olt > 0 ? 'critical' : 'online'}
                    />
                    <Tile
                        label={t.kpiTotalTraffic}
                        value={formatTraffic(kpi.total_traffic_mbps)}
                        sub={`↓ ${formatTraffic(kpi.total_traffic_in_mbps)}  ↑ ${formatTraffic(kpi.total_traffic_out_mbps)}`}
                    />
                    <Tile
                        label={t.kpiTotalOnu}
                        value={kpi.total_onu}
                        sub={`${kpi.online_onu} ${t.online} · ${kpi.offline_onu} ${t.offline} · ${kpi.unknown_onu ?? 0} ${t.unknown}`}
                        subWrap
                    />
                    <Tile
                        label={`ONU ${t.offline}`}
                        value={kpi.offline_onu}
                        sub={kpi.offline_onu > 0 ? t.offline : t.normal}
                        status={kpi.offline_onu > 10 ? 'critical' : kpi.offline_onu > 0 ? 'warning' : 'online'}
                    />
                    <Tile
                        label={t.kpiActiveAlarms}
                        value={kpi.active_alarms}
                        sub={`${kpi.critical_alarms} ${t.critical}`}
                        status={kpi.critical_alarms > 0 ? 'critical' : kpi.active_alarms > 0 ? 'warning' : 'online'}
                    />
                    <Tile
                        label={t.kpiOpticalHealth}
                        value={`${kpi.optical_health_percent}%`}
                        sub={t.kpiOpticalSubtitle}
                        status={
                            kpi.optical_health_percent > 90 ? 'online'
                                : kpi.optical_health_percent > 70 ? 'warning' : 'critical'
                        }
                    />
                </div>
            )}

            {/* Band 1 — trafik agregat + komposisi optik */}
            <div className="wall-band">
                <Panel title={t.wallTrafficTitle} meta={t.chartLast24h}>
                    {traffic.length > 0 ? (
                        <ResponsiveContainer width="100%" height="100%">
                            {/* Tanpa Tooltip: tidak ada kursor di wallboard. Nilai terkini
                  sudah ada di tile Total Trafik. */}
                            <AreaChart data={traffic} margin={{ top: 4, right: 24, bottom: 0, left: 0 }}>
                                <defs>
                                    <linearGradient id="wallIn" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="0%" stopColor="var(--color-noc-cyan)" stopOpacity={0.45} />
                                        <stop offset="100%" stopColor="var(--color-noc-cyan)" stopOpacity={0.02} />
                                    </linearGradient>
                                    <linearGradient id="wallOut" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="0%" stopColor="var(--color-noc-cyan-soft)" stopOpacity={0.35} />
                                        <stop offset="100%" stopColor="var(--color-noc-cyan-soft)" stopOpacity={0.02} />
                                    </linearGradient>
                                </defs>
                                <CartesianGrid stroke="rgba(163,208,216,0.16)" vertical={false} />
                                <XAxis
                                    dataKey="time"
                                    tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-mono)' }}
                                    stroke="rgba(148,163,184,0.15)"
                                    interval="preserveStartEnd"
                                    minTickGap={48}
                                />
                                <YAxis
                                    tick={{ fill: 'var(--color-text-secondary)', fontSize: 11, fontFamily: 'var(--font-mono)' }}
                                    stroke="rgba(148,163,184,0.15)"
                                    width={56}
                                    unit="G"
                                />
                                <Area
                                    type="monotone"
                                    dataKey="traffic_in_gbps"
                                    stroke="var(--color-noc-cyan)"
                                    strokeWidth={2.5}
                                    fill="url(#wallIn)"
                                    isAnimationActive={false}
                                />
                                <Area
                                    type="monotone"
                                    dataKey="traffic_out_gbps"
                                    stroke="var(--color-noc-cyan-soft)"
                                    strokeWidth={2.5}
                                    fill="url(#wallOut)"
                                    isAnimationActive={false}
                                />
                            </AreaChart>
                        </ResponsiveContainer>
                    ) : (
                        <div className="grid h-full place-items-center wall-sub">{t.chartNoData}</div>
                    )}
                </Panel>

                <Panel title={t.wallOpticalTitle} meta={`${opticalSlices.total} ${t.rxMeasuredOnu}`}>
                    {/* Tanpa justify-center: kalau ruang mepet, overflow bakal
                        kebagi atas-bawah dan bikin donut keliatan kepotong.
                        Ring yang flex, legend tetap ukuran aslinya. */}
                    <div className="flex h-full flex-col gap-2">
                        <div className="wall-donut-wrap">
                            {/* Ring dibungkus sendiri: wrap = ruang yang tersedia,
                                ring = kotak persegi hasil clamp dua sumbu */}
                            <div className="wall-donut-ring">
                                {/* Donut dekoratif — angka pastinya ada di legend di bawah */}
                                <div
                                    aria-hidden="true"
                                    className="wall-donut"
                                    style={{ background: `conic-gradient(from -90deg, ${opticalSlices.stops})` }}
                                />
                                <div className="wall-donut-center">
                                    <span className="wall-donut-value metric-glow">{healthy}%</span>
                                    <span className="wall-label">{t.labelHealthy}</span>
                                </div>
                            </div>
                        </div>


                        <ul className="wall-donut-legend space-y-1">

                            {opticalSlices.rows.map((r) => (
                                <li key={r.key} style={{ color: r.color }}>
                                    <div className="flex items-baseline justify-between gap-2">
                                        <span className="wall-sub" style={{ color: r.color }}>{r.label}</span>
                                        <span className="wall-sub" style={{ color: r.color }}>{r.value}</span>
                                    </div>
                                    <div className="wall-bar">
                                        <div
                                            className="wall-bar-fill"
                                            style={{
                                                width: `${opticalSlices.total ? (r.value / opticalSlices.total) * 100 : 0}%`,
                                            }}
                                        />
                                    </div>
                                </li>
                            ))}
                        </ul>
                    </div>
                </Panel>
            </div>

            {/* Band 2 — armada OLT + alarm aktif */}
            <div className="wall-band">
                <Panel title={t.wallFleetTitle} meta={`${olts.length} OLT`}>
                    <ul className="flex h-full flex-col gap-0.5">
                        {fleet.slice(fleetPageClamped * FLEET_ROWS, fleetPageClamped * FLEET_ROWS + FLEET_ROWS).map((o) => (
                            <li
                                key={o.id}
                                className={cn(
                                    'wall-row',
                                    o.status === 'offline' && 'wall-row-critical',
                                    o.status === 'online' && o.low_rx_onu > 0 && 'wall-row-warning'
                                )}
                            >
                                <span
                                    aria-hidden="true"
                                    className={cn(
                                        'h-2 w-2 flex-shrink-0 rounded-full',
                                        o.status === 'online' ? 'bg-noc-emerald'
                                            : o.status === 'offline' ? 'bg-noc-rose' : 'bg-text-muted'
                                    )}
                                />
                                <span className="flex min-w-0 flex-1 flex-col">
                                    <span className="truncate text-text-primary">{o.name}</span>
                                    {o.total_onu === 0 && (o.traffic_in_mbps + o.traffic_out_mbps) > 0 && (
                                        <span
                                            className="font-mono text-[clamp(0.6rem,0.7vw,0.8rem)] text-noc-amber"
                                            title="Trafik ini dari interface uplink OLT (SNMP). Counter ONU OLT ini belum ada karena baris PON-nya belum ter-polling — bukan berarti OLT tidak melayani pelanggan."
                                        >
                                            ⚠ data ONU belum ter-polling
                                        </span>
                                    )}
                                </span>
                                <span className="hidden w-36 text-right sm:inline">
                                    {o.online_onu}/{o.total_onu} ONU
                                    {o.unknown_onu > 0 && (
                                        <span
                                            className="text-noc-amber"
                                            title={`${o.unknown_onu} ${t.unknown}`}
                                        >
                                            {' '}({o.unknown_onu} ?)
                                        </span>
                                    )}
                                </span>
                                <span className="w-24 text-right text-noc-cyan">
                                    {formatTraffic(o.traffic_in_mbps + o.traffic_out_mbps)}
                                </span>
                                <span className="hidden w-16 text-right lg:inline">{formatTemp(o.temperature)}</span>
                                <span
                                    className={cn(
                                        'w-14 text-right',
                                        o.active_alarms > 0 ? 'text-noc-rose' : 'text-text-muted'
                                    )}
                                >
                                    {o.active_alarms} ALM
                                </span>
                            </li>
                        ))}
                        {fleetPages > 1 && (
                            <li className="wall-sub flex items-center gap-2 px-1 pt-0.5">
                                <span>Halaman {fleetPageClamped + 1} dari {fleetPages}</span>
                                <span className="flex items-center gap-1" aria-hidden="true">
                                    {Array.from({ length: fleetPages }, (_, i) => (
                                        <span
                                            key={i}
                                            className={cn(
                                                'h-1.5 w-1.5 rounded-full',
                                                i === fleetPageClamped ? 'bg-noc-cyan' : 'bg-text-muted/40'
                                            )}
                                        />
                                    ))}
                                </span>
                            </li>
                        )}
                    </ul>
                </Panel>

                <Panel title={t.wallAlarmTitle} meta={`${openAlarms.length} ${t.active}`}>
                    {openAlarms.length > 0 ? (
                        <ul className="flex h-full flex-col gap-0.5">
                            {openAlarms.slice(0, ALARM_ROWS).map((a) => (
                                <li
                                    key={a.id}
                                    className={cn(
                                        'wall-row',
                                        a.severity === 'critical' && 'wall-row-critical',
                                        a.severity === 'warning' && 'wall-row-warning'
                                    )}
                                >
                                    <span
                                        className={cn(
                                            'w-10 flex-shrink-0 font-bold',
                                            a.severity === 'critical' ? 'text-noc-rose'
                                                : a.severity === 'warning' ? 'text-noc-amber' : 'text-noc-cyan'
                                        )}
                                    >
                                        {a.severity === 'critical' ? 'SEV1' : a.severity === 'warning' ? 'SEV2' : 'SEV3'}
                                    </span>
                                    <span
                                        className="min-w-0 flex-1 truncate text-text-primary"
                                        title={`${a.olt_name}${a.pon_label ? ` · ${a.pon_label}` : ''}${a.onu_name ? ` · ${a.onu_name}` : (a.onu_serial ? ` · ${a.onu_serial}` : '')}`}
                                    >
                                        {shortOltName(a.olt_name)}
                                        {a.pon_label ? ` · ${a.pon_label}` : ''}
                                        {a.onu_name ? ` · ${a.onu_name}` : (a.onu_serial ? ` · ${a.onu_serial}` : '')}
                                    </span>
                                    <span className="hidden w-24 flex-shrink-0 truncate text-right uppercase lg:inline">
                                        {a.type === 'los' && a.disconnect_reason ? disconnectReasonLabel(a.disconnect_reason) : a.type.replace(/_/g, ' ')}
                                    </span>
                                    {a.rx_power !== null && (
                                        <span className="w-24 flex-shrink-0 text-right text-noc-rose">
                                            {formatDbm(a.rx_power)}
                                        </span>
                                    )}
                                </li>
                            ))}
                            {openAlarms.length > ALARM_ROWS && (
                                <li className="wall-sub px-1 pt-0.5">+{openAlarms.length - ALARM_ROWS}</li>
                            )}
                        </ul>
                    ) : (
                        <div className="grid h-full place-items-center">
                            <span className="wall-sub text-noc-emerald">{t.wallAllClear}</span>
                        </div>
                    )}
                </Panel>
            </div>

            {/* Ticker Rx terlemah. Daftar dirender dua kali dan track digeser -50%,
          itu yang bikin loop-nya mulus tanpa jeda. Salinan kedua aria-hidden
          supaya screen reader tidak membaca dobel. */}
            <div className="wall-ticker">
                <span className="wall-label wall-ticker-label text-noc-amber">{t.wallWorstRxLabel}</span>
                <div className="wall-ticker-mask">
                <div className="wall-ticker-track">
                    {[0, 1].map((copy) => (
                        <div
                            key={copy}
                            className="flex flex-shrink-0 gap-9"
                            aria-hidden={copy === 1 ? 'true' : undefined}
                        >
                            {worst.map((o) => (
                                <span key={`${copy}-${o.id}`} className="flex items-baseline gap-2 font-mono text-[clamp(0.62rem,0.8vw,0.9rem)]">
                                    <span className="text-text-secondary">{o.olt_name}</span>
                                    <span className="text-text-muted">{o.pon_label}</span>
                                    <span className="break-words whitespace-normal text-text-primary">{o.name || o.serial_number}</span>
                                    <span style={{ color: getRxColor(o.rx_power >= -27 ? 'warning' : o.rx_power >= -30 ? 'critical' : 'very_critical') }}>
                                        {formatDbm(o.rx_power)}
                                    </span>
                                </span>
                            ))}
                        </div>
                    ))}
                </div>
                </div>
            </div>
        </main>

            {/* Banner ONU terputus — strip ramping di ATAS layar, BUKAN modal
              tengah (modal + backdrop menutupi panel monitoring). Tanpa
              backdrop, jadi wallboard tetap terlihat penuh. Dirender di luar
              .wallboard supaya aturan `.wallboard > *` z-index 1 tidak ikut. */}
            {popup && (
                <div
                    className="wall-popup-banner"
                    role="alert"
                    aria-live="assertive"
                    aria-label={`ONU terputus: ${popup.onuName}`}
                >
                    <div className="wall-popup-banner-body">
                        <span className="wall-popup-kicker">⚠ ONU TERPUTUS</span>
                        <span className="wall-popup-name">{popup.onuName}</span>
                        <span className="wall-popup-sub">
                            {popup.oltName}
                            {popup.ponLabel ? ` · PON ${popup.ponLabel}` : ''}
                        </span>
                        <span className="wall-popup-meta">
                            {popup.reason ? disconnectReasonLabel(popup.reason) : 'LOS'}
                            {popup.rxPower !== null && ` · ${formatDbm(popup.rxPower)}`}
                            {` · ${popup.at}`}
                        </span>
                        {popup.onuSerial && (
                            <span className="wall-popup-serial">{popup.onuSerial}</span>
                        )}
                        {popupCount > 1 && (
                            <span className="wall-popup-burst">
                                +{popupCount - 1} ONU lain terputus
                            </span>
                        )}
                    </div>
                    <button
                        type="button"
                        onClick={dismissPopup}
                        className="wall-popup-close"
                        aria-label="Tutup notifikasi"
                    >
                        ×
                    </button>
                </div>
            )}
        </>
    );
}
