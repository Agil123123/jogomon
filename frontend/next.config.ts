import type { NextConfig } from "next";

// Backend yang diproxy oleh rewrites. Default = deployment standar
// (backend di host yang sama, :8100) supaya instalasi non-Docker
// tidak berubah. Di Docker Compose, BACKEND_INTERNAL_URL di-pass
// sebagai build-arg (http://backend:8100) karena rewrites DIBAKAR
// ke .next/routes-manifest.json saat `next build` — nilainya harus
// sudah benar pada saat build, bukan saat `next start`.
// (nginx di depan juga memproxy /api dan /ws langsung ke backend,
// jadi rewrites ini adalah jalur cadangan kalau frontend diakses
// langsung tanpa nginx.)

const BACKEND = (process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8100").replace(/\/$/, "");

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${BACKEND}/api/:path*` },
      { source: "/health", destination: `${BACKEND}/health` },
      { source: "/ws", destination: `${BACKEND}/ws` },
      { source: "/ws/:path*", destination: `${BACKEND}/ws/:path*` },
    ];
  },
};

export default nextConfig;
