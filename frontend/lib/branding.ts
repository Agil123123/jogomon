// ============================================================
// White-label branding — merek diambil dari konfigurasi backend.
//
// GET /api/branding (publik, tanpa auth) mengembalikan merek aktif
// dari env BRAND_* (lihat docs/white-label.md). Diambil sekali lalu
// disimpan di zustand store. Kalau fetch gagal (backend down /
// endpoint belum ada), fallback ke merek default JOGO-MON/Joglonet
// supaya UI tetap jalan.
//
// String i18n yang mengandung {app} / {company} diganti dengan merek
// aktif lewat applyBranding() (dipakai di lib/i18n.ts).
// ============================================================
import { useEffect } from 'react';
import { create } from 'zustand';

export interface Branding {
  appName: string;
  companyName: string;
  tagline: string;
  logoUrl: string;
}

/** Merek default = merek produksi saat ini. */
export const DEFAULT_BRANDING: Branding = {
  appName: 'JOGO-MON',
  companyName: 'Joglonet',
  tagline: '',
  logoUrl: '',
};

interface BrandingStore extends Branding {
  loaded: boolean;
  fetchBranding: () => Promise<void>;
}

let _inFlight: Promise<void> | null = null;

export const useBrandingStore = create<BrandingStore>((set, get) => ({
  ...DEFAULT_BRANDING,
  loaded: false,
  fetchBranding: async () => {
    if (get().loaded) return;
    if (_inFlight) {
      await _inFlight;
      return;
    }
    _inFlight = (async () => {
      try {
        // /api/branding direwrite ke backend :8100 oleh next.config
        // (dev :3100) maupun nginx (prod) — tanpa auth, tanpa token.
        const res = await fetch('/api/branding', { credentials: 'same-origin' });
        if (res.ok) {
          const data = (await res.json()) as {
            app_name?: unknown;
            company_name?: unknown;
            tagline?: unknown;
            logo_url?: unknown;
          };
          set({
            appName:
              typeof data.app_name === 'string' && data.app_name.trim()
                ? data.app_name.trim()
                : DEFAULT_BRANDING.appName,
            companyName:
              typeof data.company_name === 'string' && data.company_name.trim()
                ? data.company_name.trim()
                : DEFAULT_BRANDING.companyName,
            tagline: typeof data.tagline === 'string' ? data.tagline : '',
            logoUrl: typeof data.logo_url === 'string' ? data.logo_url.trim() : '',
            loaded: true,
          });
        } else {
          set({ loaded: true });
        }
      } catch {
        // Backend belum menjawab — tetap pakai merek default.
        set({ loaded: true });
      } finally {
        _inFlight = null;
      }
    })();
    await _inFlight;
  },
}));

/**
 * Hook komponen: pastikan branding dimuat, kembalikan nilainya.
 * Sekaligus menjaga document.title sesuai merek aktif (pengaman kalau
 * metadata SSR sempat memakai fallback saat build).
 */
export function useBranding(): Branding & { loaded: boolean } {
  const branding = useBrandingStore();
  const { fetchBranding, loaded, appName } = branding;
  useEffect(() => {
    fetchBranding();
  }, [fetchBranding]);
  useEffect(() => {
    if (loaded && typeof document !== 'undefined') {
      document.title = `${appName} — OLT Monitoring`;
    }
  }, [loaded, appName]);
  return branding;
}

/** Ganti placeholder {app} / {company} di string i18n dengan merek aktif. */
export function applyBranding(text: string, brand: Branding): string {
  return text.replaceAll('{app}', brand.appName).replaceAll('{company}', brand.companyName);
}
