import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Landing page publik di rute root "/".
// - Pengunjung yang BELUM login (tanpa cookie jm_token) melihat
//   landing page statis (frontend/public/landing.html).
// - Pengguna yang SUDAH login (cookie jm_token ada) lanjut ke dashboard.
// - Rute lain (/login, /api, /ws, dst) tidak disentuh middleware ini.
//
// Landing page isinya merek komersial Pantau, jadi HANYA aktif di
// instalasi Pantau. Penentunya dibakar saat build (NEXT_PUBLIC_*):
//   - NEXT_PUBLIC_LANDING_ENABLED=true/false = override eksplisit, atau
//   - NEXT_PUBLIC_BRAND_APP_NAME=Pantau (dari build-arg BRAND_APP_NAME).
// Instalasi JOGO-MON (produksi Joglonet, tanpa BRAND_* saat build)
// tidak menampilkan landing — root berperilaku seperti semula
// (dashboard, lalu diarahkan ke /login oleh auth store).
const landingFlag = (process.env.NEXT_PUBLIC_LANDING_ENABLED || "")
  .trim()
  .toLowerCase();
const buildBrand = (process.env.NEXT_PUBLIC_BRAND_APP_NAME || "")
  .trim()
  .toLowerCase();
const LANDING_ENABLED =
  landingFlag === "true" || (landingFlag !== "false" && buildBrand === "pantau");

export function middleware(request: NextRequest) {
  if (LANDING_ENABLED && request.nextUrl.pathname === "/") {
    const token = request.cookies.get("jm_token");
    if (!token) {
      const url = request.nextUrl.clone();
      url.pathname = "/landing.html";
      url.search = "";
      // Di belakang nginx/Cloudflare, request.url berprotokol https
      // (X-Forwarded-Proto) tapi host-nya loopback server Next sendiri
      // (mis. https://localhost:3100) yang melayani HTTP polos.
      // Rewrite ke URL itu membuat Next mem-proxy via TLS ke port HTTP
      // -> EPROTO "wrong version number" -> 500. Paksa http untuk
      // loopback supaya rewrite tetap internal.
      if (
        url.hostname === "localhost" ||
        url.hostname === "127.0.0.1" ||
        url.hostname === "::1"
      ) {
        url.protocol = "http:";
      }
      return NextResponse.rewrite(url);
    }
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/"],
};
