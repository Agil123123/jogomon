'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';
import { useTranslation } from '@/lib/i18n';
import { useAuthStore } from '@/lib/store';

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
  const { t } = useTranslation();
  const pathname = usePathname();
  const mainRef = useRef<HTMLElement>(null);
  const token = useAuthStore((state) => state.token);
  const [toasts, setToasts] = useState<Array<LiveAlarm & { key: string }>>([]);

  const closeSidebar = useCallback(() => setSidebarOpen(false), []);

  useEffect(() => {
    if (!token || typeof window === 'undefined') return;
    const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${wsProtocol}//${window.location.host}/ws?token=${encodeURIComponent(token)}`);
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
  }, [token]);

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
    <div className="flex h-screen overflow-hidden bg-transparent relative">
      {/* Root is transparent on purpose: the fixed .earth-bg layer (and the
          body gradients) live behind it. An opaque bg here is what made the
          Earth invisible on the live page (fix1). */}
      {/* Earth-from-space layer (local SVG disc + glow, decorative). */}
      <div aria-hidden="true" className="earth-bg" />
      {/* Keyboard users jump straight past nav into telemetry (a11y: skip-links) */}
      <a href="#main-content" className="skip-link">
        {t.skipToContent}
      </a>

      {/* Mobile scrim — decorative; Escape and the drawer close button are the
          real dismiss affordances, so keep it out of the a11y tree */}
      {sidebarOpen && (
        <div
          aria-hidden="true"
          className="fixed inset-0 z-30 bg-black/60 backdrop-blur-sm lg:hidden"
          onClick={closeSidebar}
        />
      )}

      <div className="fixed right-4 top-4 z-[100] flex w-[min(92vw,400px)] flex-col gap-3" aria-live="assertive">
        {toasts.map((toast) => (
          <div key={toast.key} className="rounded-lg border border-noc-rose/50 bg-surface-panel/95 p-4 shadow-2xl shadow-black/40 backdrop-blur" role="alert">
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

      <div className="fixed right-4 top-4 z-[100] flex w-[min(92vw,400px)] flex-col gap-3" aria-live="assertive">
        {toasts.map((toast) => (
          <div key={toast.key} className="rounded-lg border border-noc-rose/50 bg-surface-panel/95 p-4 shadow-2xl shadow-black/40 backdrop-blur" role="alert">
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

      {/* Sidebar */}
      <Sidebar isOpen={sidebarOpen} onClose={closeSidebar} />

      {/* Main content */}
      <div className="relative z-[1] flex flex-1 flex-col overflow-hidden">
        <TopBar onMenuClick={() => setSidebarOpen(true)} sidebarOpen={sidebarOpen} />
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
