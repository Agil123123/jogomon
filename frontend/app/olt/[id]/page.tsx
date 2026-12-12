'use client';

import React, { useEffect, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { MainLayout } from '@/components/layout/MainLayout';
import { KPICard } from '@/components/dashboard/KPICard';
import { OLTUplinkTrafficCard } from '@/components/olt/OLTUplinkTrafficCard';
import { PONTrafficBreakdown } from '@/components/olt/PONTrafficBreakdown';
import { useAuthStore } from '@/lib/store';
import { useTranslation } from '@/lib/i18n';
import { deleteProvisioningOnu, fetchOLTDetail, fetchPONONUs, rebootProvisioningOnu, renameProvisioningOnu } from '@/lib/api';
import { OLTEditModal } from '@/components/olt/OLTEditModal';
import {
  cn, formatDbm, formatPercent, formatTemp, formatUptime, formatTraffic,
  timeAgo, getBeaconClass, classifyRxPower, getRxColor, disconnectReasonLabel,
  decodeHtmlEntities,
} from '@/lib/utils';
import type { OLTDetail, ONUDetail } from '@/lib/mock-data';

// Polish #22: salin dengan feedback per-tombol ("✓ Disalin" ~2 detik).
// copySerial modul-level diganti copyWithFeedback di dalam komponen.
function useCopyFeedback() {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const copyWithFeedback = (key: string, text: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text).catch(() => {});
    setCopiedKey(key);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopiedKey(null), 2000);
  };
  return { copiedKey, copyWithFeedback };
}

// A3 (Remote OLT): IP privat (RFC1918) — browser hanya bisa membuka web UI
// OLT bila berada di jaringan kantor/VPN yang merutekan ke IP tersebut.
function isPrivateIp(ip: string): boolean {
  const parts = ip.split('.').map((x) => parseInt(x, 10));
  if (parts.length !== 4 || parts.some((n) => Number.isNaN(n))) return false;
  const [a, b] = parts;
  return a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
}

// Polish #19 (lanjutan, 4 Des 13:xx WIB): sel trafik per-ONU — SATU komponen
// untuk SEMUA status (online / offline / unknown / stale).
// Akar masalah: sel trafik sebelumnya punya DUA cabang render — cabang
// online + tanpa trafik me-render "—" dengan onMouseEnter/onMouseLeave
// (tooltip muncul, mis. PONIJAN), sedangkan cabang `else` (status apa pun
// selain 'online' — offline SAIDIN, unknown) me-render "—" polos TANPA
// handler, sehingga tooltip tidak pernah muncul untuk baris offline
// (verifikasi visual 4 Des 12:56 WIB: hover presisi + tahan 3 detik,
// diulang 3 cara, tidak ada elemen tooltip di DOM).
// Handler di sini dipasang di SELURUH <td> (bukan hanya glyph "—" yang
// kecil) supaya hover di mana saja di dalam sel memunculkan tooltip —
// tooltip sebelumnya sensitif penempatan (baru muncul bila hover tepat
// mendarat di tanda "—"). Wording HSGQ vs non-HSGQ TIDAK diubah.
// Logika tampil dipertahankan persis seperti sebelumnya: "—" bila ONU
// tidak online ATAU (online tapi kedua counter null); nilai ↓/↑ hanya
// bila online dan minimal satu counter ada (nilai lama yang tersimpan di
// DB untuk ONU offline tetap tidak ditampilkan, seperti sebelumnya).
function OnuTrafficCell({ onu, vendor, onShowTip, onHideTip }: {
  onu: ONUDetail;
  vendor?: string | null;
  onShowTip: (e: React.MouseEvent, text: string) => void;
  onHideTip: () => void;
}) {
  const hasTraffic = onu.traffic_in_mbps != null || onu.traffic_out_mbps != null;
  const showDash = onu.status !== 'online' || !hasTraffic;
  const tipText = vendor?.startsWith('HSGQ')
    ? 'Trafik per-ONU belum terbaca untuk ONU ini (counter SNMP belum ter-polling)'
    : 'Trafik per-ONU tidak tersedia untuk perangkat ini — hanya OLT HSGQ yang punya counter per-ONU';
  return (
    <td
      className="font-mono text-xs"
      onMouseEnter={showDash ? (e) => onShowTip(e, tipText) : undefined}
      onMouseLeave={showDash ? onHideTip : undefined}
    >
      {showDash ? (
        <span className="text-text-muted cursor-help underline decoration-dotted underline-offset-2">—</span>
      ) : (
        <span>
          <span className="text-noc-cyan font-medium">↓ {formatTraffic(onu.traffic_in_mbps)}</span>
          <span className="text-text-muted mx-1">/</span>
          <span className="text-noc-emerald font-medium">↑ {formatTraffic(onu.traffic_out_mbps)}</span>
        </span>
      )}
    </td>
  );
}

export default function OLTDetailPage() {
  const params = useParams();
  const router = useRouter();
  const { isAuthenticated, hasHydrated, hydrate, user } = useAuthStore();
  const { t } = useTranslation();

  const [olt, setOlt] = useState<OLTDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [expandedPon, setExpandedPon] = useState<string | null>(null);
  const [onus, setOnus] = useState<Record<string, ONUDetail[]>>({});
  const [loadingOnus, setLoadingOnus] = useState<string | null>(null);
  const [showEdit, setShowEdit] = useState(false);
  const [onuQuery, setOnuQuery] = useState<Record<string,string>>({});
  const [onuStatus, setOnuStatus] = useState<Record<string,'all'|'online'|'offline'>>({});
  // Rename manual ONU (A2) + aksi ONU (A4).
  const [renameTarget, setRenameTarget] = useState<{ ponId: string; onu: ONUDetail } | null>(null);
  const [renameName, setRenameName] = useState('');
  const [renameBusy, setRenameBusy] = useState(false);
  // Hapus ONU (A4) — konfirmasi 1 lapis (revisi 2 Des 20:54: tidak perlu ketik nama).
  const [deleteTarget, setDeleteTarget] = useState<{ ponId: string; onu: ONUDetail } | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  // Dropdown aksi ONU (Reboot / Rename / Delete) — fixed position agar tidak
  // terpotong container scroll tabel; anchor = posisi tombol yang diklik.
  const [menuAnchor, setMenuAnchor] = useState<{ top: number; left: number; ponId: string; onu: ONUDetail } | null>(null);
  const [rebootBusy, setRebootBusy] = useState<string | null>(null);
  const [onuActionMsg, setOnuActionMsg] = useState<string | null>(null);
  // Polish #19 (sisa): tooltip trafik "—" — atribut title native TIDAK
  // muncul di verifikasi visual (4 Des 11:04 WIB, hover 3 detik). Ganti
  // dengan tooltip kustom fixed-position (pola yang sama seperti menuAnchor)
  // agar pasti ter-render saat hover dan tidak terpotong container scroll
  // tabel. Wording HSGQ vs non-HSGQ tidak berubah (lihat sel trafik).
  const [trafficTip, setTrafficTip] = useState<{ top: number; left: number; text: string } | null>(null);
  const showTrafficTip = (e: React.MouseEvent, text: string) => {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setTrafficTip({ top: r.top, left: r.left + r.width / 2, text });
  };
  // Polish #22: feedback salin per-tombol.
  const { copiedKey, copyWithFeedback } = useCopyFeedback();

  useEffect(() => { hydrate(); }, [hydrate]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!isAuthenticated) { router.push('/login'); return; }
    const oltId = params.id as string;
    if (!oltId) return;

    fetchOLTDetail(oltId).then((data) => {
      setOlt(data);
      setLoading(false);
    }).catch(() => setLoading(false));
  }, [isAuthenticated, hasHydrated, router, params.id]);

  const reloadDetail = async () => {
    const oltId = params.id as string;
    if (!oltId) return;
    try {
      const data = await fetchOLTDetail(oltId);
      setOlt(data);
      // ONU cache bisa basi setelah edit; reset supaya di-fetch ulang saat expand.
      setOnus({});
      setExpandedPon(null);
    } catch (error) {
      console.error('Failed to reload OLT detail:', error);
    }
  };

  const togglePon = async (ponId: string) => {
    if (expandedPon === ponId) {
      setExpandedPon(null);
      return;
    }
    setExpandedPon(ponId);
    if (!onus[ponId]) {
      setLoadingOnus(ponId);
      try {
        const data = await fetchPONONUs(params.id as string, ponId);
        setOnus((prev) => ({ ...prev, [ponId]: data }));
      } catch (error) {
        console.error('Failed to load ONUs:', error);
      }
      setLoadingOnus(null);
    }
  };

  const reloadPonOnus = async (ponId: string) => {
    try {
      const data = await fetchPONONUs(params.id as string, ponId);
      setOnus((prev) => ({ ...prev, [ponId]: data }));
    } catch (error) {
      console.error('Failed to reload ONUs:', error);
    }
  };

  // Rename manual ONU (A2) — nama diketik NOC, UPPERCASE, maks 26 karakter.
  const openRename = (ponId: string, onu: ONUDetail) => {
    setRenameTarget({ ponId, onu });
    setRenameName((onu.name || '').toUpperCase());
    setOnuActionMsg(null);
  };

  const submitRename = async () => {
    if (!renameTarget) return;
    const cleaned = renameName.trim().toUpperCase();
    if (!cleaned) { setOnuActionMsg('Nama ONU tidak boleh kosong.'); return; }
    if (cleaned.length > 26) { setOnuActionMsg(`Nama ONU maksimal 26 karakter (saat ini ${cleaned.length}).`); return; }
    setRenameBusy(true);
    setOnuActionMsg(null);
    try {
      const r = await renameProvisioningOnu(renameTarget.onu.id, { name: cleaned });
      if (r.result === 'applied') {
        setOnuActionMsg(`Rename berhasil: ${r.onu_name_old || ''} → ${r.onu_name_new || cleaned}.`);
        setRenameTarget(null);
        await reloadPonOnus(renameTarget.ponId);
      } else {
        setOnuActionMsg(`Rename ${r.result}: ${r.error || ''}`);
      }
    } catch (e) {
      setOnuActionMsg(e instanceof Error ? e.message : 'Gagal rename ONU');
    } finally {
      setRenameBusy(false);
    }
  };

  // Reboot ONU (A1) — dari dropdown aksi; hanya untuk ONU online.
  const submitReboot = async (ponId: string, onu: ONUDetail) => {
    if (!window.confirm(`Reboot ONU ${onu.onu_id} (${onu.name || 'tanpa nama'})? ONU akan mati sebentar lalu online lagi.`)) return;
    setRebootBusy(onu.id);
    setOnuActionMsg(null);
    try {
      const r = await rebootProvisioningOnu(onu.id);
      setOnuActionMsg(r.result === 'applied'
        ? (r.note || `Perintah reboot terkirim ke ONU ${onu.onu_id} — verifikasi ONU kembali online di polling berikutnya.`)
        : `Reboot ${r.result}: ${r.error || ''}`);
      await reloadPonOnus(ponId);
    } catch (e) {
      setOnuActionMsg(e instanceof Error ? e.message : 'Gagal reboot ONU');
    } finally {
      setRebootBusy(null);
    }
  };

  // Dropdown aksi ONU — buka menu di posisi tombol (fixed, tidak terpotong
  // scroll tabel); buka ke atas bila ruang di bawah tidak cukup.
  // Polish #23: flip juga bila menu melewati BAWAH section PON yang sedang
  // dibuka (bukan cuma viewport) — menu baris terakhir menutupi header
  // PON berikutnya. Section ditandai [data-pon-section].
  const openMenu = (e: React.MouseEvent<HTMLButtonElement>, ponId: string, onu: ONUDetail) => {
    const r = e.currentTarget.getBoundingClientRect();
    const menuH = 124;
    const section = e.currentTarget.closest('[data-pon-section]');
    const sectionBottom = section ? section.getBoundingClientRect().bottom : window.innerHeight;
    const limit = Math.min(window.innerHeight, sectionBottom);
    const top = (r.bottom + menuH > limit) ? Math.max(8, r.top - menuH - 4) : r.bottom + 4;
    setMenuAnchor({ top, left: Math.max(8, r.right - 144), ponId, onu });
    setOnuActionMsg(null);
  };

  // Hapus ONU (A4) — konfirmasi 1 lapis (tidak perlu ketik nama).
  const openDelete = (ponId: string, onu: ONUDetail) => {
    setDeleteTarget({ ponId, onu });
    setOnuActionMsg(null);
  };

  const submitDelete = async () => {
    if (!deleteTarget) return;
    setDeleteBusy(true);
    setOnuActionMsg(null);
    try {
      const r = await deleteProvisioningOnu(deleteTarget.onu.id);
      if (r.result === 'applied') {
        const note = r.reregistered
          ? ' ONU hilang sesaat lalu terdaftar ulang otomatis — cabut fisik bila ingin permanen.'
          : (r.note ? ` ${r.note}` : '');
        setOnuActionMsg(`Hapus berhasil: ${r.onu_name || ''} (PON ${r.pon_label}, ONU ${r.onu_index}).${note}`);
        setDeleteTarget(null);
        await reloadPonOnus(deleteTarget.ponId);
      } else {
        setOnuActionMsg(`Hapus ${r.result}: ${r.error || ''}`);
      }
    } catch (e) {
      setOnuActionMsg(e instanceof Error ? e.message : 'Gagal hapus ONU');
    } finally {
      setDeleteBusy(false);
    }
  };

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
          <div className="w-8 h-8 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
        </div>
      </MainLayout>
    );
  }

  if (!olt) {
    return (
      <MainLayout>
        <div className="flex flex-col items-center justify-center h-full gap-4 min-h-[60vh]">
          <span className="label-caps text-text-muted">{t.oltNotFound}</span>
          <button onClick={() => router.push('/')} className="btn-secondary">
            {t.backToFleet}
          </button>
        </div>
      </MainLayout>
    );
  }

  const totalOltTraffic = (olt.traffic_in_mbps || 0) + (olt.traffic_out_mbps || 0);

  // A3 (Remote OLT, Opsi A — link langsung). web_enabled di DB berarti
  // "polling memakai web", BUKAN "web UI ada": web UI HSGQ tetap ada di
  // port 80 meski web_enabled=false — jadi link web selalu ditampilkan.
  // Skema https hanya untuk port 443 (VSOL Ngabean .26).
  const webPort = olt.web_port ?? 80;
  const webScheme = webPort === 443 ? 'https' : 'http';
  const webUrl = `${webScheme}://${olt.ip_address}${(webScheme === 'http' && webPort === 80) || (webScheme === 'https' && webPort === 443) ? '' : `:${webPort}`}`;
  const sshCmd = `ssh ${olt.ssh_username || 'admin'}@${olt.ip_address} -p ${olt.ssh_port}`;

  return (
    <MainLayout>
      <div className="space-y-6">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="flex items-center gap-4">
            <button
              onClick={() => router.push('/')}
              className="text-text-muted hover:text-noc-cyan transition-colors p-1.5 rounded-lg hover:bg-white/[0.04]"
              title={t.backToFleet}
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="15 18 9 12 15 6" />
              </svg>
            </button>
            <div>
              <div className="flex items-center gap-3">
                <h1 className="text-xl font-bold text-text-primary tracking-tight">{olt.name}</h1>
                <div className={getBeaconClass(olt.status)} />
                <span className={cn(
                  olt.status === 'online' ? 'badge-online' : 'badge-critical'
                )}>
                  {olt.status === 'online' ? t.online : t.offline}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-3 mt-1">
                <span className="font-mono text-xs text-text-muted">{olt.vendor}</span>
                <span className="text-text-muted">·</span>
                <span className="font-mono text-xs text-text-secondary">{olt.ip_address}</span>
                <span className="text-text-muted">·</span>
                <span className="font-mono text-xs text-noc-cyan">SSH :{olt.ssh_port}</span>
                <span className="text-text-muted">·</span>
                <span className="font-mono text-xs text-noc-emerald">SNMP :{olt.snmp_port}</span>
              </div>
            </div>
          </div>

          {/* Quick status badges */}
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs text-text-muted bg-surface-2 px-3 py-1 rounded-md border border-white/[0.06]">
              {t.colLastPoll}: <span className="text-text-secondary">{timeAgo(olt.last_poll)}</span>
            </span>
            {(user?.role === 'admin' || user?.role === 'super_admin') && (
              <button onClick={() => setShowEdit(true)} className="btn-secondary !h-8 !px-4" title={t.editOlt}>
                {t.editOlt}
              </button>
            )}
          </div>
        </div>

        {/* Stat Cards: Total OLT Traffic, CPU, RAM, Temp, Uptime, Total ONU */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          {/* Total Traffic for this OLT */}
          <KPICard
            title={t.metricOltTraffic}
            value={formatTraffic(totalOltTraffic)}
            subtitle={`↓ ${formatTraffic(olt.traffic_in_mbps)} | ↑ ${formatTraffic(olt.traffic_out_mbps)}`}
            status={olt.status === 'online' ? 'online' : 'offline'}
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <polyline points="23 6 13.5 15.5 8.5 10.5 1 18" />
                <polyline points="17 6 23 6 23 12" />
              </svg>
            }
          />

          {/* CPU — Blocker 2: sembunyikan bila tidak tersedia (null),
              jangan tampil "—" yang terlihat rusak. CPU tersedia di HSGQ
              (SSH) + HIOSO/VSOL (web); RAM hanya HIOSO/VSOL; suhu board
              tidak disediakan vendor mana pun (kartu suhu praktis selalu
              tersembunyi sampai ada sumbernya). */}
          {olt.cpu_usage !== null && olt.cpu_usage !== undefined && (
          <KPICard
            title={t.metricCpu}
            value={formatPercent(olt.cpu_usage)}
            subtitle={t.metricCpuSubtitle}
            status={olt.cpu_usage && olt.cpu_usage > 80 ? 'critical' : 'online'}
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="4" y="4" width="16" height="16" rx="2" /><rect x="9" y="9" width="6" height="6" /><line x1="9" y1="1" x2="9" y2="4" /><line x1="15" y1="1" x2="15" y2="4" /><line x1="9" y1="20" x2="9" y2="23" /><line x1="15" y1="20" x2="15" y2="23" /></svg>
            }
          />
          )}

          {/* Memory — Blocker 2: sembunyikan bila tidak tersedia. */}
          {olt.memory_usage !== null && olt.memory_usage !== undefined && (
          <KPICard
            title={t.metricRam}
            value={formatPercent(olt.memory_usage)}
            subtitle={t.metricRamSubtitle}
            status={olt.memory_usage && olt.memory_usage > 80 ? 'critical' : 'online'}
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M6 19v-3" /><path d="M10 19v-3" /><path d="M14 19v-3" /><path d="M18 19v-3" /><rect x="2" y="5" width="20" height="9" rx="2" /></svg>
            }
          />
          )}

          {/* Temperature — Blocker 2: sembunyikan bila tidak tersedia. */}
          {olt.temperature !== null && olt.temperature !== undefined && (
          <KPICard
            title={t.metricTemp}
            value={formatTemp(olt.temperature)}
            subtitle={t.metricTempSubtitle}
            status={olt.temperature && olt.temperature > 60 ? 'warning' : 'online'}
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0z" /></svg>
            }
          />
          )}

          {/* Uptime */}
          <KPICard
            title={t.colUptime}
            value={formatUptime(olt.uptime)}
            subtitle={t.uptimeSubtitle}
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10" /><polyline points="12 6 12 12 16 14" /></svg>
            }
          />

          {/* Total ONU */}
          <KPICard
            title={t.kpiTotalOnu}
            value={olt.total_onu}
            subtitle={`${olt.online_onu} ${t.online}`}
            status="online"
            icon={
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M5 12.55a11 11 0 0114.08 0" /><path d="M1.42 9a16 16 0 0121.16 0" /><path d="M8.53 16.11a6 6 0 016.95 0" /><circle cx="12" cy="20" r="1" /></svg>
            }
          />
        </div>

        {/* 1. TRAFFIC UPLINK SECTION: Uplink ports & 24h Area Chart */}
        <OLTUplinkTrafficCard
          uplinks={olt.uplinks || []}
          history={olt.traffic_history || []}
          oltName={olt.name}
        />

        {/* Akses Perangkat — Remote OLT (A3, Opsi A: link langsung, tanpa proxy). */}
        <div className="noc-card p-4">
          <h3 className="label-caps">Akses Perangkat</h3>
          <div className="mt-3 flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-text-muted w-14">Web UI:</span>
              <a href={webUrl} target="_blank" rel="noopener noreferrer" className="font-mono text-sm text-noc-cyan hover:underline break-all">{webUrl}</a>
              <button onClick={() => copyWithFeedback('web', webUrl)} className="shrink-0 px-2 py-1 text-[0.68rem] rounded border border-white/10 bg-white/[0.03] text-text-secondary hover:text-noc-cyan transition-colors" title="Salin URL web">{copiedKey === 'web' ? '✓ Disalin' : 'Salin'}</button>
              <a href={webUrl} target="_blank" rel="noopener noreferrer" className="btn-secondary !h-8 !px-4">Buka Web OLT</a>
            </div>
            {olt.ssh_enabled && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-text-muted w-14">SSH:</span>
                <code className="font-mono text-xs text-text-secondary bg-white/[0.03] px-2 py-1 rounded border border-white/[0.06] break-all">{sshCmd}</code>
                <button onClick={() => copyWithFeedback('ssh', sshCmd)} className="shrink-0 px-2 py-1 text-[0.68rem] rounded border border-white/10 bg-white/[0.03] text-text-secondary hover:text-noc-cyan transition-colors" title="Salin perintah SSH">{copiedKey === 'ssh' ? '✓ Disalin' : 'Salin'}</button>
              </div>
            )}
            {olt.telnet_enabled && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-text-muted w-14">Telnet:</span>
                <code className="font-mono text-xs text-text-secondary bg-white/[0.03] px-2 py-1 rounded border border-white/[0.06]">{olt.ip_address}:{olt.telnet_port ?? 23}</code>
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-text-muted w-14">IP:</span>
              <span className="font-mono text-xs text-text-secondary">{olt.ip_address}</span>
              <button onClick={() => copyWithFeedback('ip', olt.ip_address)} className="shrink-0 px-2 py-1 text-[0.68rem] rounded border border-white/10 bg-white/[0.03] text-text-secondary hover:text-noc-cyan transition-colors" title="Salin IP">{copiedKey === 'ip' ? '✓ Disalin' : 'Salin IP'}</button>
            </div>
            {isPrivateIp(olt.ip_address) && (
              <p className="text-[0.72rem] text-text-muted">IP ini privat — pastikan perangkat Anda terhubung ke jaringan kantor/VPN agar bisa dibuka.</p>
            )}
          </div>
        </div>

        {/* 2. TRAFFIC PON SECTION: Capacity utilization & throughput per PON port */}
        <PONTrafficBreakdown
          pons={olt.pons || []}
        />

        {/* 3. PON & ONU Detailed Table with Drilldown */}
        <div className="noc-card overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 border-b border-white/[0.06]">
            <div>
              <h3 className="label-caps">{t.ponBreakdownTitle}</h3>
              <p className="text-[0.68rem] text-text-muted mt-0.5">{t.ponClickHint}</p>
            </div>
            <span className="font-mono text-xs text-text-muted">{olt.pons.length} {t.ponPortsUnit}</span>
          </div>

          <div className="divide-y divide-white/[0.04]">
            {olt.pons.map((pon) => (
              <div key={pon.id} data-pon-section>
                {/* PON row button */}
                <button
                  onClick={() => togglePon(pon.id)}
                  className="w-full flex items-center gap-4 px-4 py-3.5 hover:bg-white/[0.02] transition-colors text-left"
                >
                  <svg
                    width="14"
                    height="14"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    className={cn(
                      'transition-transform duration-200 text-text-muted flex-shrink-0',
                      expandedPon === pon.id && 'rotate-90 text-noc-cyan'
                    )}
                  >
                    <polyline points="9 18 15 12 9 6" />
                  </svg>

                  <div className={getBeaconClass(pon.status)} />

                  <span className="font-mono text-sm font-bold text-noc-cyan min-w-[85px]">
                    PON {pon.slot}/{pon.port}
                  </span>

                  <div className="flex flex-wrap items-center gap-4 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="label-caps text-[0.55rem]">{t.chartTotal}:</span>
                      <span className="font-mono text-xs font-semibold text-text-primary">{pon.total_onu}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="label-caps text-[0.55rem] text-noc-emerald">{t.colPonOnline}:</span>
                      <span className="font-mono text-xs font-semibold text-noc-emerald">{pon.online_onu}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="label-caps text-[0.55rem] text-noc-rose">{t.colPonOffline}:</span>
                      <span className={cn('font-mono text-xs font-semibold', pon.offline_onu > 0 ? 'text-noc-rose' : 'text-text-muted')}>
                        {pon.offline_onu}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="label-caps text-[0.55rem] text-noc-amber">{t.colPonLowRx}:</span>
                      <span className={cn('font-mono text-xs font-semibold', pon.low_rx_onu > 0 ? 'text-noc-amber' : 'text-text-muted')}>
                        {pon.low_rx_onu}
                      </span>
                    </div>
                    {/* PON Port Traffic Live */}
                    <div className="flex items-center gap-1.5 ml-auto font-mono text-xs bg-white/[0.02] px-2.5 py-1 rounded border border-white/[0.04]">
                      <span className="label-caps text-[0.55rem] text-noc-cyan">{t.colPonTraffic}:</span>
                      <span className="text-noc-cyan font-bold">↓ {formatTraffic(pon.traffic_in_mbps)}</span>
                      <span className="text-text-muted">/</span>
                      <span className="text-noc-emerald font-bold">↑ {formatTraffic(pon.traffic_out_mbps)}</span>
                    </div>
                  </div>
                </button>

                {/* Expanded ONU list */}
                {expandedPon === pon.id && (
                  <div className="bg-surface-dim/50 border-t border-white/[0.04] p-2">
                    <div className="px-3 py-1.5 text-xs font-mono font-medium text-text-secondary border-b border-white/[0.04] flex items-center justify-between">
                      <span>{t.onuSubscribersTitle} PON {pon.slot}/{pon.port}</span>
                      <span className="text-text-muted">
                        Live {pon.total_onu} · Daftar {onus[pon.id]?.length || 0}
                        {(() => { const sc = (onus[pon.id] || []).filter((o) => o.is_stale).length; return sc > 0 ? (<> · <span className="text-noc-amber font-semibold">{sc} tidak terlihat di snapshot live</span></>) : null; })()}
                      </span>
                    </div>
                    {(() => { const sc = (onus[pon.id] || []).filter((o) => o.is_stale).length; return sc > 0 ? (
                      <div className="px-3 py-1.5 text-[0.68rem] text-noc-amber bg-noc-amber/5 border-b border-white/[0.04]">
                        {sc} baris tidak terlihat di snapshot live — akan dihapus otomatis oleh pruning bila tetap tidak muncul. Hitungan Live (dari snapshot OLT) adalah yang benar; selisih dengan jumlah Daftar adalah baris stale ini.
                      </div>
                    ) : null; })()}
                    {loadingOnus === pon.id ? (
                      <div className="flex items-center justify-center py-6">
                        <div className="w-5 h-5 border-2 border-noc-cyan/30 border-t-noc-cyan rounded-full animate-spin" />
                      </div>
                    ) : onus[pon.id] && onus[pon.id].length > 0 ? (
                      <>
                      {/* ONU filter bar - A+C polish */}
                      <div className="flex flex-wrap items-center gap-2 px-1 pb-2">
                        <div className="flex items-center gap-1.5 flex-1 min-w-[180px]">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-text-muted shrink-0"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
                          <input value={onuQuery[pon.id] || '' } onChange={(e)=> setOnuQuery(prev=> ({...prev, [pon.id]: e.target.value}))} placeholder={t.colOnuName + ' / ' + t.colSerial + '...'} className="noc-input !h-7 !py-1 !text-xs flex-1 min-w-0" />
                        </div>
                        <div className="flex items-center gap-1.5">
                          {(['all','online','offline'] as const).map(s=> (
                            <button key={s} onClick={()=> setOnuStatus(prev=> ({...prev, [pon.id]: s}))} className={cn('filter-chip !min-h-0 !py-1 !px-2 text-[0.62rem]', (onuStatus[pon.id]||'all')===s && 'filter-chip-active')}>{s==='all' ? 'Semua' : s==='online' ? t.online : t.offline}</button>
                          ))}
                        </div>
                        <span className="ml-auto font-mono text-[0.68rem] text-text-muted">{(() => { const q=(onuQuery[pon.id]||'').toLowerCase(); const f=onuStatus[pon.id]||'all'; const list=onus[pon.id]||[]; const fl=list.filter(o=>{ const ms=f==='all'||o.status===f; const hay=((o.name||'')+' '+o.serial_number+' '+o.onu_id).toLowerCase(); const mq=!q||hay.includes(q); return ms&&mq; }); return `${fl.length}/${list.length}`; })()} ONU</span>
                      </div>
                      <div className="overflow-x-auto overscroll-x-contain -mx-2 px-2">
                        <table className="noc-table min-w-[960px]">
                          <thead>
                            <tr>
                              <th className="!bg-surface-dim w-12">ID</th>
                              <th className="!bg-surface-dim min-w-[260px] max-w-[360px]">{t.colOnuName}</th>
                              <th className="!bg-surface-dim">{t.colStatus}</th>
                              <th className="!bg-surface-dim">{t.colRxPower}</th>
                              <th className="!bg-surface-dim">{t.colTxPower}</th>
                              <th className="!bg-surface-dim">{t.colOnuTraffic}</th>
                              {/* Polish #19(a): kolom JARAK disembunyikan bila tidak ada
                                  ONU di PON ini yang punya data jarak (HSGQ tidak
                                  menyediakan jarak; VSOL/HIOSO/C-Data punya). */}
                              {((onus[pon.id] || []).some((o) => o.distance != null)) && <th className="!bg-surface-dim">{t.colDistance}</th>}
                              <th className="!bg-surface-dim">{t.colLastSeen}</th>
                              {(user?.role === 'admin' || user?.role === 'super_admin') && <th className="!bg-surface-dim">Aksi</th>}
                            </tr>
                          </thead>
                          <tbody>
                            {(() => {
                              const q=(onuQuery[pon.id]||'').toLowerCase();
                              const st=onuStatus[pon.id]||'all';
                              const filtered=(onus[pon.id]||[]).filter(o=>{ const ms=st==='all'||o.status===st; const hay=((o.name||'')+' '+(o.serial_number||'')+' '+o.onu_id).toLowerCase(); const mq=!q||hay.includes(q); return ms&&mq; });
                              if(filtered.length===0) return (<tr><td colSpan={(user?.role === 'admin' || user?.role === 'super_admin') ? 9 : 8} className="py-8 text-center"><span className="label-caps text-text-muted">Tidak ada ONU cocok filter</span></td></tr>);
                              return filtered.map((onu) => {
                              const rxClass = classifyRxPower(onu.rx_power);
                              const rxColor = getRxColor(rxClass);
                              const rxBadge = rxClass==='normal' ? 'badge-online' : rxClass==='warning' ? 'badge-warning' : rxClass==='critical' || rxClass==='very_critical' ? 'badge-critical' : 'badge-offline';
                              return (
                                <tr key={onu.id}>
                                  <td className="text-text-primary font-semibold font-mono text-xs">{onu.onu_id}</td>
                                  <td className="min-w-[260px] max-w-[360px]">
                                    <div className="flex flex-col gap-0.5">
                                      <span className={cn('font-medium text-[0.78rem] leading-tight break-words whitespace-normal', onu.name ? 'text-text-primary' : 'text-text-muted italic')} title={decodeHtmlEntities(onu.name) || ''}>{decodeHtmlEntities(onu.name) || '— tanpa nama'}</span>
                                      <span className="flex items-center gap-1.5">
                                        <span className="font-mono text-[0.68rem] text-text-secondary break-all whitespace-normal" title={onu.serial_number || ''}>{onu.serial_number || '—'}</span>
                                        {onu.serial_number && (<button onClick={()=> copyWithFeedback(`serial:${onu.id}`, onu.serial_number!)} className="shrink-0 p-0.5 rounded hover:bg-white/10 text-text-muted hover:text-noc-cyan transition-colors" title={copiedKey === `serial:${onu.id}` ? 'Disalin!' : 'Salin serial'} aria-label="Salin serial">{copiedKey === `serial:${onu.id}` ? (<span className="font-mono text-[0.68rem] font-bold text-noc-emerald">✓</span>) : (<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v3"/></svg>)}</button>)}
                                      </span>
                                    </div>
                                  </td>
                                  <td>
                                    <span className="flex flex-col items-start gap-0.5">
                                      <span className={cn(onu.status === 'online' ? 'badge-online' : 'badge-critical')}>{onu.status === 'online' ? t.online : t.offline}</span>
                                      {onu.status !== 'online' && onu.disconnect_reason && (
                                        <span className="font-mono text-[0.62rem] text-noc-cyan">{disconnectReasonLabel(onu.disconnect_reason)}</span>
                                      )}
                                      {onu.is_stale && (
                                        <span className="badge-warning" title={onu.last_seen_live ? `Terakhir terlihat di snapshot live: ${onu.last_seen_live}` : 'Tidak pernah terlihat di snapshot live'}>
                                          Tidak terlihat di snapshot live{onu.last_seen_live ? ` · ${timeAgo(onu.last_seen_live)}` : ''}
                                        </span>
                                      )}
                                      {/* Polish #20: duplikat serial — baris stale yang serial-nya
                                          sama dengan baris live (ONU terdaftar ulang dengan
                                          nomor ONU baru). Bukan dihapus (Sraten dikecualikan
                                          dari pruning) — ditandai di tampilan. */}
                                      {onu.duplicate_of_onu_id && (
                                        <span className="badge-warning" title={`Serial ${onu.serial_number} juga terdaftar sebagai ONU ${onu.duplicate_of_onu_id} (baris live). ONU ini terdaftar ulang dengan nomor ONU baru; baris lama ditahan, bukan dihapus.`}>
                                          Duplikat dari ONU {onu.duplicate_of_onu_id}
                                        </span>
                                      )}
                                    </span>
                                  </td>
                                  <td><span className={cn('inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-xs font-mono font-semibold', rxBadge)} title={rxClass}><span className="w-1.5 h-1.5 rounded-full shrink-0" style={{background: rxColor}} />{formatDbm(onu.rx_power)}</span></td>
                                  <td className="text-text-secondary font-mono text-xs">{formatDbm(onu.tx_power)}</td>
                                  {/* ONU Traffic — satu komponen untuk semua status
                                      (lihat OnuTrafficCell di atas): cabang offline
                                      sebelumnya me-render "—" polos tanpa handler. */}
                                  <OnuTrafficCell onu={onu} vendor={olt.vendor} onShowTip={showTrafficTip} onHideTip={() => setTrafficTip(null)} />
                                  {((onus[pon.id] || []).some((o) => o.distance != null)) && <td className="text-text-secondary font-mono text-xs">{onu.distance !== null ? `${onu.distance} m` : '—'}</td>}
                                  <td className="text-text-muted font-mono text-xs">{timeAgo(onu.last_seen)}</td>
                                  {(user?.role === 'admin' || user?.role === 'super_admin') && (
                                    <td>
                                      <button
                                        onClick={(e) => openMenu(e, pon.id, onu)}
                                        className="px-2.5 py-1 text-[0.68rem] rounded border border-white/10 bg-white/[0.03] text-text-secondary hover:text-noc-cyan hover:border-noc-cyan/40 transition-colors"
                                        aria-haspopup="menu"
                                        aria-expanded={menuAnchor?.onu.id === onu.id}
                                        title="Aksi ONU: Reboot / Rename / Delete"
                                      >
                                        Aksi ▾
                                      </button>
                                    </td>
                                  )}
                                </tr>
                              );
                              })
                            })()}
                          </tbody>
                        </table>
                      </div>
                      </>
                    ) : (
                      <div className="py-6 text-center">
                        <span className="label-caps text-text-muted">{t.noOnuData}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Pesan hasil aksi ONU (rename/reboot/hapus) */}
        {onuActionMsg && (
          <div className="rounded-md border border-white/10 bg-surface-2 p-4 text-sm text-text-secondary">
            {onuActionMsg}
            <button onClick={() => setOnuActionMsg(null)} className="ml-3 text-text-muted hover:text-text-primary">Tutup</button>
          </div>
        )}
      </div>

      {showEdit && olt && (
        <OLTEditModal
          olt={olt}
          onClose={() => setShowEdit(false)}
          onUpdated={() => { setShowEdit(false); reloadDetail(); }}
          onDeleted={() => { setShowEdit(false); router.push('/'); }}
        />
      )}

      {/* Modal Rename ONU manual (A2) */}
      {renameTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => !renameBusy && setRenameTarget(null)}>
          <div className="w-full max-w-md rounded-lg border border-white/10 bg-surface-1 p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-base font-bold text-text-primary">Rename ONU manual</h3>
            <p className="mt-1 text-sm text-text-muted">
              ONU {renameTarget.onu.onu_id} — nama saat ini: <span className="font-mono text-text-secondary">{renameTarget.onu.name || '— tanpa nama'}</span>
            </p>
            <label className="mt-4 block text-xs font-medium text-text-secondary">Nama baru (UPPERCASE, maks 26 karakter)</label>
            <input
              value={renameName}
              onChange={(e) => setRenameName(e.target.value.toUpperCase())}
              maxLength={26}
              placeholder="CONTOH NAMA PELANGGAN"
              className="noc-input mt-1 w-full font-mono"
              autoFocus
              disabled={renameBusy}
            />
            <div className="mt-1 flex items-center justify-between text-[0.68rem] text-text-muted">
              <span>Preview: <span className="font-mono text-text-secondary">{renameName.trim().toUpperCase() || '—'}</span></span>
              <span className="font-mono">{renameName.length}/26</span>
            </div>
            <p className="mt-2 text-[0.72rem] text-text-muted">Nama disimpan permanen di OLT (web rename + save). Hanya untuk ONU online.</p>
            <div className="mt-4 flex items-center justify-end gap-2">
              <button onClick={() => !renameBusy && setRenameTarget(null)} className="btn-secondary" disabled={renameBusy}>Batal</button>
              <button onClick={submitRename} className="btn-primary" disabled={renameBusy || !renameName.trim()}>
                {renameBusy ? 'Menyimpan…' : 'Simpan'}
              </button>
            </div>
          </div>
        </div>
      )}
      {/* Modal Hapus ONU (A4) — konfirmasi 1 lapis, destruktif (tidak perlu ketik nama). */}
      {deleteTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={() => !deleteBusy && setDeleteTarget(null)}>
          <div className="w-full max-w-md rounded-lg border border-red-500/30 bg-surface-1 p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-base font-bold text-red-300">Hapus ONU (deregister)</h3>
            <div className="mt-2 text-sm text-text-secondary">
              <p>Nama: <span className="font-mono text-text-primary">{deleteTarget.onu.name || '— tanpa nama'}</span></p>
              <p>ONU: <span className="font-mono">{deleteTarget.onu.onu_id}</span> · Status: <span className="font-mono">{deleteTarget.onu.status}</span></p>
            </div>
            <div className="mt-3 rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-[0.8rem] text-amber-200">
              <p>• Internet pelanggan ONU ini akan <strong>putus</strong> (deregister dari OLT).</p>
              <p className="mt-1">• Kalau ONU masih tercolok, ONU akan <strong>terdaftar ulang otomatis dalam hitungan detik</strong> — hapus permanen butuh cabut fisik dulu.</p>
              <p className="mt-1">• Baris ONU di JOGO-MON tidak langsung hilang (dibersihkan pruning job). Aksi ini tercatat di audit dan tidak bisa dihapus.</p>
            </div>
            <div className="mt-4 flex items-center justify-end gap-2">
              <button onClick={() => !deleteBusy && setDeleteTarget(null)} className="btn-secondary" disabled={deleteBusy}>Batal</button>
              <button
                onClick={submitDelete}
                className="px-4 py-2 rounded bg-red-600 text-white text-sm font-medium hover:bg-red-500 transition-colors disabled:opacity-40"
                disabled={deleteBusy}
              >
                {deleteBusy ? 'Menghapus…' : 'Ya, Hapus'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Dropdown aksi ONU (Reboot / Rename / Delete) — fixed position. */}
      {menuAnchor && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setMenuAnchor(null)} />
          <div
            className="fixed z-50 w-36 overflow-hidden rounded-md border border-white/10 bg-surface-1 shadow-xl"
            style={{ top: menuAnchor.top, left: menuAnchor.left }}
            role="menu"
            aria-label={`Aksi ONU ${menuAnchor.onu.onu_id}`}
          >
            <button
              role="menuitem"
              disabled={menuAnchor.onu.status !== 'online' || rebootBusy === menuAnchor.onu.id}
              onClick={() => { const a = menuAnchor; setMenuAnchor(null); submitReboot(a.ponId, a.onu); }}
              className="block w-full px-3 py-2 text-left text-[0.78rem] text-text-secondary hover:bg-white/[0.06] hover:text-noc-cyan transition-colors disabled:opacity-40"
              title={menuAnchor.onu.status !== 'online' ? 'Reboot hanya untuk ONU online' : 'Reboot ONU'}
            >
              Reboot
            </button>
            <button
              role="menuitem"
              disabled={menuAnchor.onu.status !== 'online'}
              onClick={() => { const a = menuAnchor; setMenuAnchor(null); openRename(a.ponId, a.onu); }}
              className="block w-full px-3 py-2 text-left text-[0.78rem] text-text-secondary hover:bg-white/[0.06] hover:text-noc-cyan transition-colors disabled:opacity-40"
              title={menuAnchor.onu.status !== 'online' ? 'Rename hanya untuk ONU online' : 'Rename ONU manual'}
            >
              Rename
            </button>
            <button
              role="menuitem"
              onClick={() => { const a = menuAnchor; setMenuAnchor(null); openDelete(a.ponId, a.onu); }}
              className="block w-full px-3 py-2 text-left text-[0.78rem] text-red-300 hover:bg-red-500/10 transition-colors"
              title="Hapus ONU (deregister) — destruktif"
            >
              Delete
            </button>
          </div>
        </>
      )}

      {/* Tooltip trafik "—" (polish #19 sisa) — fixed, di atas sel, tidak
          terpotong container scroll tabel. pointer-events-none supaya hover
          tidak "menangkap" mouse dan tooltip tidak berkedip. */}
      {trafficTip && (
        <div
          className="pointer-events-none fixed z-50 max-w-[320px] -translate-x-1/2 -translate-y-full rounded-md border border-noc-cyan/40 bg-surface-1 px-3 py-2 text-xs leading-relaxed text-text-primary shadow-xl"
          style={{ top: trafficTip.top - 6, left: Math.max(170, Math.min(trafficTip.left, window.innerWidth - 170)) }}
          role="tooltip"
        >
          {trafficTip.text}
        </div>
      )}
    </MainLayout>
  );
}
