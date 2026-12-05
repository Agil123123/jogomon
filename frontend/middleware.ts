import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Landing page publik di rute root "/".
// - Pengunjung yang BELUM login (tanpa cookie jm_token) melihat
//   landing page statis (frontend/public/landing.html).
// - Pengguna yang SUDAH login (cookie jm_token ada) lanjut ke dashboard.
// - Rute lain (/login, /api, /ws, dst) tidak disentuh middleware ini.
export function middleware(request: NextRequest) {
  if (request.nextUrl.pathname === "/") {
    const token = request.cookies.get("jm_token");
    if (!token) {
      return NextResponse.rewrite(new URL("/landing.html", request.url));
    }
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/"],
};
