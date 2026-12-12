'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';
import { useTranslation } from '@/lib/i18n';
import { useAuthStore } from '@/lib/store';
import { apiMe } from '@/lib/api';

type LiveAlarm = {
  alarm_id?: string;
  severity?: string;
  status?: string;
  type?: string;
  message?: string;
  onu_name?: string | null;
  onu_serial?: string | null;
  olt_name?: string | null;
  pon_label?: string | null;
};

export function MainLayout({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Sidebar desktop bisa disembunyiin (tombol di TopBar) — preferensi disimpan
  // di localStorage supaya tetap tersembunyi setelah refresh. Mobile tidak
  // terpengaruh: drawer mobile tetap pakai sidebarOpen.
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    try {
      return window.localStorage.getItem('jogomon-sidebar-collapsed') === '1';
    } catch {
      return false;
    }
  });
  const { t } = useTranslation();
  const pathname = usePathname();
  const mainRef = useRef<HTMLElement>(null);
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const user = useAuthStore((state) => state.user);
  const loginStore = useAuthStore((state) => state.login);
  const [toasts, setToasts] = useState<Array<LiveAlarm & { key: string }>>([]);
  // Posisi awal sentuhan untuk deteksi swipe (drawer mobile).
  const touchStartRef = useRef<{ x: number; y: number } | null>(null);

  const closeSidebar = useCallback(() => setSidebarOpen(false), []);
  const toggleSidebarCollapsed = useCallback(
    () => setSidebarCollapsed((current) => !current),
    []
  );

  useEffect(() => {
    try {
      window.localStorage.setItem('jogomon-sidebar-collapsed', sidebarCollapsed ? '1' : '0');
    } catch { /* abaikan: storage penuh / mode privat */ }
  }, [sidebarCollapsed]);

  // Swipe drawer mobile: geser kiri di drawer/scrim = tutup; geser kanan dari
  // tepi kiri layar = buka. Hanya aktif di bawah breakpoint lg (desktop pakai
  // tombol collapse). Tidak ada preventDefault — scroll & tap tidak terganggu.
  const handleTouchStart = useCallback((event: React.TouchEvent) => {
    const touch = event.touches[0];
    touchStartRef.current = { x: touch.clientX, y: touch.clientY };
  }, []);

  const handleTouchEnd = useCallback(
    (event: React.TouchEvent) => {
      const start = touchStartRef.current;
      touchStartRef.current = null;
      if (!start) return;
      const touch = event.changedTouches[0];
      const dx = touch.clientX - start.x;
      const dy = touch.clientY - start.y;
      // Abaikan scroll vertikal.
      if (Math.abs(dy) > Math.abs(dx)) return;
      if (typeof window !== 'undefined' && window.matchMedia('(min-width: 1024px)').matches) return;
      if (sidebarOpen && dx < -60) {
        closeSidebar();
      } else if (!sidebarOpen && start.x <= 32 && dx > 60) {
        setSidebarOpen(true);
      }
    },
    [sidebarOpen, closeSidebar]
  );

  // Segarkan identitas dari /auth/me sekali per sesi: role super_admin
  // dan banner impersonasi harus mengikuti token, bukan localStorage lama.
  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;
    apiMe().then((me) => { if (!cancelled) loginStore(me); }).catch(() => {});
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAuthenticated]);

  useEffect(() => {
    if (!isAuthenticated || typeof window === 'undefined') return;
    const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${wsProtocol}//${window.location.host}/ws`);
    ws.onmessage = (event) => {
      try {
        const envelope = JSON.parse(event.data) as { event?: string; data?: LiveAlarm };
        if (envelope.event !== 'alarm' || !envelope.data || envelope.data.status === 'closed') return;
        const alarm = envelope.data;
        const key = `${alarm.alarm_id || alarm.message || 'alarm'}-${Date.now()}`;
        setToasts((current) => [...current, { ...alarm, key }].slice(-4));
        window.setTimeout(() => setToasts((current) => current.filter((item) => item.key !== key)), 10000);
      } catch { /* ignore malformed WS frames */ }
    };
    return () => ws.close();
  }, [isAuthenticated]);

  // Escape closes the mobile drawer — every overlay needs a keyboard
  // escape route, not just a tappable scrim (a11y: escape-routes).
  useEffect(() => {
    if (!sidebarOpen) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeSidebar();
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [sidebarOpen, closeSidebar]);

  // Route change: collapse the drawer and reset the scroll container so the
  // next page doesn't inherit the previous scroll offset (nav: back-behavior).
  useEffect(() => {
    setSidebarOpen(false);
    mainRef.current?.scrollTo({ top: 0 });
  }, [pathname]);

  return (
    <div
      className="flex h-screen overflow-hidden bg-transparent relative"
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
    >
      {/* Root is transparent on purpose: the fixed .earth-bg layer (and the
          body gradients) live behind it. An opaque bg here is what made the
          Earth invisible on the live page (fix1). */}
      {/* Earth-from-space layer (local SVG disc + glow, decorative). */}
      {/* Keyboard users jump straight past nav into telemetry (a11y: skip-links) */}
      <a href="#main-content" className="skip-link">
        {t.skipToContent}
      </a>

      {/* Mobile scrim — decorative; Escape and the drawer close button are the
          real dismiss affordances, so keep it out of the a11y tree */}
      {sidebarOpen && (
        <div
          aria-hidden="true"
          className="fixed inset-0 z-30 bg-black/60 lg:hidden"
          onClick={closeSidebar}
        />
      )}

      <div className="fixed right-4 top-4 z-[100] flex w-[min(92vw,400px)] flex-col gap-3" aria-live="assertive">
        {toasts.map((toast) => (
          <div key={toast.key} className="rounded-lg border border-noc-rose/50 bg-surface-1 p-4 shadow-2xl shadow-black/40" role="alert">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="font-mono text-xs font-bold uppercase tracking-wider text-noc-rose">ONU TERPUTUS</div>
                <div className="mt-1 break-words font-semibold text-text-primary">{toast.onu_name || toast.onu_serial || 'ONU tidak dikenal'}</div>
                <div className="mt-1 text-xs text-text-secondary">{toast.olt_name || 'OLT'}{toast.pon_label ? ` · PON ${toast.pon_label}` : ''}</div>
                {toast.onu_name && toast.onu_serial && <div className="mt-1 break-all font-mono text-[0.65rem] text-text-muted">{toast.onu_serial}</div>}
              </div>
              <button type="button" onClick={() => setToasts((current) => current.filter((item) => item.key !== toast.key))} className="text-text-muted hover:text-text-primary" aria-label="Tutup notifikasi">×</button>
            </div>
          </div>
        ))}
      </div>

      {/* Polish #22: container toast kedua (duplikat identik) dihapus — satu
          alarm dirender dua kali (toast ganda). Satu container, satu toast
          per aksi. Feedback "Disalin" ditangani per-tombol di oltdetail. */}
      {/* Sidebar */}
      <Sidebar isOpen={sidebarOpen} onClose={closeSidebar} collapsed={sidebarCollapsed} />

      {/* Main content */}
      <div className="relative z-[1] flex flex-1 flex-col overflow-hidden">
        <TopBar
          onMenuClick={() => setSidebarOpen(true)}
          sidebarOpen={sidebarOpen}
          onToggleCollapse={toggleSidebarCollapsed}
          sidebarCollapsed={sidebarCollapsed}
        />
        {user?.impersonated_by && (
          <div className="border-b border-noc-amber/50 bg-noc-amber/10 px-4 py-2 text-center text-xs font-semibold text-noc-amber" role="alert">
            Mode support: Anda masuk sebagai {user.username} (impersonasi oleh {user.impersonated_by}, maks 15 menit). Logout untuk mengakhiri.
          </div>
        )}
        <main
          ref={mainRef}
          id="main-content"
          aria-label={t.landmarkMainContent}
          tabIndex={-1}
          className="flex-1 overflow-y-auto p-4 lg:p-6"
        >
          {children}
        </main>
      </div>
    </div>
  );
}
