import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains",
  subsets: ["latin"],
  display: "swap",
});

/** Merek default — dipakai kalau backend tidak bisa dihubungi saat build/render.
 *  Bisa di-override saat build via env BRAND_APP_NAME / BRAND_COMPANY_NAME
 *  (dipakai Dockerfile frontend supaya instalasi baru langsung bermerek benar);
 *  default tetap JOGO-MON/Joglonet supaya instalasi produksi tidak berubah. */
const DEFAULT_BRAND = {
  appName: process.env.BRAND_APP_NAME || 'JOGO-MON',
  companyName: process.env.BRAND_COMPANY_NAME || 'Joglonet',
};

/**
 * Ambil merek aktif dari backend untuk judul tab browser (SSR).
 * Backend diasumsikan di host yang sama (:8100) sesuai deployment standar;
 * override via BRANDING_API_URL kalau backend ada di host lain.
 * Gagal/timeout -> fallback ke merek default; build TIDAK boleh gagal.
 * (Di runtime, useBranding() di lib/branding.ts juga menjaga document.title
 * sesuai merek aktif, jadi tab tetap benar walau build memakai fallback.)
 */
async function fetchServerBranding(): Promise<{ appName: string; companyName: string }> {
  const base = (process.env.BRANDING_API_URL || 'http://127.0.0.1:8100').replace(/\/$/, '');
  try {
    const res = await fetch(`${base}/api/branding`, { signal: AbortSignal.timeout(1500) });
    if (!res.ok) return DEFAULT_BRAND;
    const data = (await res.json()) as { app_name?: unknown; company_name?: unknown };
    return {
      appName:
        typeof data.app_name === 'string' && data.app_name.trim()
          ? data.app_name.trim()
          : DEFAULT_BRAND.appName,
      companyName:
        typeof data.company_name === 'string' && data.company_name.trim()
          ? data.company_name.trim()
          : DEFAULT_BRAND.companyName,
    };
  } catch {
    return DEFAULT_BRAND;
  }
}

export async function generateMetadata(): Promise<Metadata> {
  const brand = await fetchServerBranding();
  return {
    title: `${brand.appName} — OLT Monitoring`,
    description: `Real-time GPON/FTTH monitoring dashboard for ${brand.companyName} NOC operations`,
  };
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="id"
      className={`${inter.variable} ${jetbrainsMono.variable} h-full antialiased`}
    >
      <head>
        {/* Init tema SEBELUM paint pertama: baca simpanan localStorage dan
            pasang data-theme di <html> supaya tidak ada kedip tema gelap
            saat tema yang disimpan adalah Terang/Hitam/Biru/Hijau.
            (ThemeSelect.tsx juga sinkron saat mount; ini hanya anti-kedip.) */}
        <script
          dangerouslySetInnerHTML={{
            __html: `try{var t=localStorage.getItem('jogomon-wall-theme');if(t==='dark'||t==='light'||t==='black'||t==='blue'||t==='green'){document.documentElement.dataset.theme=t}}catch(e){}`,
          }}
        />
      </head>
      <body className="min-h-full flex flex-col bg-surface-base text-text-primary">
        {/* Ambient glow orbs — purely decorative, hidden from the a11y tree */}
        {children}
      </body>

    </html>
  );
}
