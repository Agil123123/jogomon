'use client';

import { useCallback, useEffect, useState } from 'react';

/** Tema tampilan JOGO-MON — dipakai app-wide (dashboard + /view).
 *  Disimpan di localStorage, diterapkan ke <html data-theme>.
 *  Root layout memasang script init supaya tema diterapkan sebelum
 *  paint pertama (tanpa kedip); komponen ini sinkron saat mount. */

export type WallTheme = 'dark' | 'light' | 'black' | 'blue' | 'green';

export const WALL_THEME_KEY = 'jogomon-wall-theme';

export const WALL_THEMES: { id: WallTheme; label: string }[] = [
  { id: 'dark', label: 'Gelap' },
  { id: 'light', label: 'Terang' },
  { id: 'black', label: 'Hitam' },
  { id: 'blue', label: 'Biru' },
  { id: 'green', label: 'Hijau' },
];

export function isWallTheme(value: string | null): value is WallTheme {
  return (
    value === 'dark' ||
    value === 'light' ||
    value === 'black' ||
    value === 'blue' ||
    value === 'green'
  );
}

export function applyWallTheme(id: WallTheme) {
  document.documentElement.dataset.theme = id;
  try {
    window.localStorage.setItem(WALL_THEME_KEY, id);
  } catch {
    /* abaikan — tema tetap diterapkan untuk sesi ini. */
  }
}

/** Dropdown pemilih tema. Dipakai di TopBar (dashboard) dan header /view. */
export function ThemeSelect({
  className,
  selectClassName,
}: {
  className?: string;
  selectClassName?: string;
}) {
  const [theme, setTheme] = useState<WallTheme>('dark');

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(WALL_THEME_KEY);
      if (isWallTheme(saved)) {
        setTheme(saved);
        document.documentElement.dataset.theme = saved;
      }
    } catch {
      /* localStorage tidak tersedia — tetap Gelap. */
    }
  }, []);

  const onChange = useCallback((event: React.ChangeEvent<HTMLSelectElement>) => {
    const id = event.target.value;
    if (!isWallTheme(id)) return;
    setTheme(id);
    applyWallTheme(id);
  }, []);

  return (
    <label className={className ?? 'flex items-center gap-2 text-sm text-text-secondary'}>
      <span>Tema</span>
      <select
        value={theme}
        onChange={onChange}
        aria-label="Tema tampilan"
        className={selectClassName ?? 'noc-select w-auto py-1 text-sm'}
      >
        {WALL_THEMES.map((th) => (
          <option key={th.id} value={th.id}>
            {th.label}
          </option>
        ))}
      </select>
    </label>
  );
}
