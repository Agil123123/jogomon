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

export const metadata: Metadata = {
  title: "JOGO-MON — OLT Monitoring",
  description: "Real-time GPON/FTTH monitoring dashboard for JOGLONET NOC operations",
};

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
