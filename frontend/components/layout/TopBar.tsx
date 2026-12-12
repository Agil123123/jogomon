'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { useAuthStore } from '@/lib/store';
import { apiLogout } from '@/lib/api';
import { useTranslation } from '@/lib/i18n';
import { useRouter } from 'next/navigation';
import { cn } from '@/lib/utils';
import { ThemeSelect } from './ThemeSelect';


interface TopBarProps {
  onMenuClick: () => void;
  /** Drawer state, so the trigger can expose aria-expanded (a11y: state-in-aria) */
  sidebarOpen?: boolean;
  /** Desktop: sembunyiin/tampilin sidebar (disimpan di localStorage). */
  onToggleCollapse?: () => void;
  sidebarCollapsed?: boolean;
}

export function TopBar({ onMenuClick, sidebarOpen = false, onToggleCollapse, sidebarCollapsed = false }: TopBarProps) {
  const { user, logout } = useAuthStore();
  const { t, language, setLanguage } = useTranslation();
  const router = useRouter();
  const [timeStr, setTimeStr] = useState<string>('');

  useEffect(() => {
    const updateTime = () => {
      const now = new Date();
      setTimeStr(
        now.toLocaleTimeString('id-ID', {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          hour12: false,
        }) + ' WIB'
      );
    };
    updateTime();
    const interval = setInterval(updateTime, 1000);
    return () => clearInterval(interval);
  }, []);

  const handleLogout = async () => {
    // JM-06/07: hapus cookie sesi di server dulu, baru logout lokal.
    await apiLogout();
    logout();
    router.push('/login');
  };

  return (
    <header className="relative z-10 flex h-12 items-center justify-between border-b border-border bg-surface-1 px-4">
      {/* Left: hamburger + live indicator */}
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onMenuClick}
          // 44px hit area pulled back with -ml-2 so the icon stays visually flush
          className="-ml-2 flex min-h-11 min-w-11 items-center justify-center rounded-md text-text-muted transition-colors hover:text-text-primary [touch-action:manipulation] lg:hidden"
          aria-label={t.openMenu}
          aria-expanded={sidebarOpen}
          aria-controls="primary-nav"
        >
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
            <line x1="3" y1="6" x2="21" y2="6" />
            <line x1="3" y1="12" x2="21" y2="12" />
            <line x1="3" y1="18" x2="21" y2="18" />
          </svg>
        </button>
        {/* Desktop: tombol sembunyiin/tampilin sidebar (ikon panel + chevron:
            "<" saat sidebar tampil, ">" saat tersembunyi). Mobile pakai
            hamburger di atas; tombol ini hanya muncul di lg+. */}
        <button
          type="button"
          onClick={onToggleCollapse}
          className="-ml-2 hidden min-h-11 min-w-11 items-center justify-center rounded-md text-text-muted transition-colors hover:text-text-primary [touch-action:manipulation] lg:flex"
          aria-label={sidebarCollapsed ? t.openMenu : t.closeMenu}
          aria-expanded={!sidebarCollapsed}
          aria-controls="primary-nav"
        >
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <rect x="3" y="3" width="18" height="18" rx="2" />
            <line x1="9" y1="3" x2="9" y2="21" />
            {sidebarCollapsed ? (
              <polyline points="13 8 16 12 13 16" />
            ) : (
              <polyline points="15 8 12 12 15 16" />
            )}
          </svg>
        </button>
        {/* Polling heartbeat — beacon is decorative, the caption carries meaning
            (a11y: color-not-only) */}
        <div className="flex items-center gap-2" role="status">
          <div aria-hidden="true" className="beacon beacon-online" />
          <span className="label-caps text-text-muted">{t.liveMonitoring}</span>
        </div>
        {timeStr && (
          <span className="hidden sm:inline-block font-mono text-[0.7rem] text-text-muted bg-surface-2 px-2 py-0.5 rounded border border-border">
            {timeStr}
          </span>
        )}
      </div>

      {/* Right: tema + wallboard + language switch + user info */}
      <div className="flex items-center gap-4">
        {/* Pemilih tema (dropdown) — sama seperti di header /view, tersimpan
            di localStorage dan berlaku app-wide. */}
        <ThemeSelect />

        {/* Wallboard entry — hidden below sm because /view is built for large
            displays, not phones */}
        <Link
          href="/view"
          className="hidden sm:flex items-center gap-1.5 rounded border border-border bg-surface-2 px-2.5 py-1 font-mono text-[0.65rem] tracking-wider text-text-muted transition-colors hover:border-noc-cyan/30 hover:bg-noc-cyan/10 hover:text-noc-cyan [touch-action:manipulation]"
          aria-label={t.navWallboard}
        >
          <svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <rect x="2" y="3" width="20" height="14" rx="2" />
            <line x1="8" y1="21" x2="16" y2="21" />
            <line x1="12" y1="17" x2="12" y2="21" />
          </svg>
          <span>{t.wallEnter}</span>
        </Link>

        {/* Language Switcher — aria-pressed carries the active state; the border

            is always present (transparent when idle) so switching never shifts
            the adjacent label by 1px (layout: no-layout-shift) */}
        <div
          role="group"
          aria-label={t.languageSwitcher}
          className="flex items-center bg-surface-2 p-0.5 rounded-md border border-border"
        >
          {(['id', 'en'] as const).map((lang) => {
            const isActive = language === lang;
            return (
              <button
                key={lang}
                type="button"
                onClick={() => setLanguage(lang)}
                aria-pressed={isActive}
                aria-label={lang === 'id' ? t.langIndonesian : t.langEnglish}
                className={cn(
                  'flex items-center justify-center rounded border px-2 py-0.5 font-mono text-[0.68rem] font-medium transition-colors [touch-action:manipulation]',
                  isActive
                    ? 'border-noc-cyan/30 bg-noc-cyan/20 text-noc-cyan'
                    : 'border-transparent text-text-muted hover:text-text-primary'
                )}
              >
                <span aria-hidden="true">{lang === 'id' ? '🇮🇩 ID' : '🇬🇧 EN'}</span>
              </button>
            );
          })}
        </div>

        {user && (
          <div className="flex items-center gap-3">
            <div className="text-right">
              <p className="font-mono text-xs text-text-primary">{user.username}</p>
              <p className="font-mono text-[0.6rem] uppercase tracking-wider text-noc-cyan">
                {user.role === 'super_admin' ? 'Super Admin' : user.role === 'admin' ? t.roleAdmin : t.roleViewer}
              </p>
            </div>
            <button
              type="button"
              onClick={handleLogout}
              className="flex items-center gap-1.5 rounded px-2.5 py-1 font-mono text-[0.65rem] tracking-wider text-text-muted transition-colors hover:bg-noc-rose/10 hover:text-noc-rose border border-transparent hover:border-noc-rose/20 [touch-action:manipulation]"
              // Label text is hidden below sm, so the icon-only state still needs
              // a name (a11y: icon-button-labels)
              aria-label={t.logout}
            >
              <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4" />
                <polyline points="16 17 21 12 16 7" />
                <line x1="21" y1="12" x2="9" y2="12" />
              </svg>
              <span className="hidden sm:inline">{t.logout}</span>
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
