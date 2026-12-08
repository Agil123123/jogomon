# JOGO-MON / Pantau — frontend (Next.js)
# Build: docker build -f frontend/Dockerfile -t pantau-frontend ./frontend
# Normalnya dijalankan via docker-compose.yml di root repo.
#
# Node 20 — sama seperti server produksi (v20.20.2).
# Multi-stage: deps -> builder (npm ci + next build) -> runner
# (hanya yang dibutuhkan `next start`).
#
# PENTING: rewrites /api -> backend DIBAKAR ke .next/routes-manifest.json
# saat `next build`, jadi BACKEND_INTERNAL_URL HARUS di-pass sebagai
# build-arg (lihat docker-compose.yml). Nilai runtime TIDAK mengubah
# rewrites yang sudah dibakar. Alamat backend di jaringan compose
# selalu http://backend:8100 (nama service), jadi nilai ini stabil.

FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:20-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# Rewrites dibakar ke routes-manifest.json saat build.
ARG BACKEND_INTERNAL_URL=http://127.0.0.1:8100
ENV BACKEND_INTERNAL_URL=$BACKEND_INTERNAL_URL
# Fallback merek untuk judul tab statis saat build (dipakai kalau backend
# belum bisa dihubungi saat build; runtime tetap dikoreksi via /api/branding).
ARG BRAND_APP_NAME=JOGO-MON
ARG BRAND_COMPANY_NAME=Joglonet
ENV BRAND_APP_NAME=$BRAND_APP_NAME
ENV BRAND_COMPANY_NAME=$BRAND_COMPANY_NAME
# Landing page publik di "/" hanya untuk instalasi Pantau — penentunya
# dibakar ke middleware saat build (NEXT_PUBLIC_*). LANDING_ENABLED
# true/false = override; kosong = ikut BRAND_APP_NAME (Pantau = aktif).
ARG LANDING_ENABLED=
ENV NEXT_PUBLIC_BRAND_APP_NAME=$BRAND_APP_NAME
ENV NEXT_PUBLIC_LANDING_ENABLED=$LANDING_ENABLED
# next/font/google mengunduh font saat build — butuh internet.
RUN npm run build

FROM node:20-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
RUN apk add --no-cache curl
COPY package.json package-lock.json next.config.ts ./
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/.next ./.next
COPY --from=builder /app/public ./public
# BACKEND_INTERNAL_URL juga diset di runtime untuk jaga-jaga
# (kalau Next.js membaca next.config.ts saat start).
ENV BACKEND_INTERNAL_URL=http://backend:8100
# Frontend TIDAK dipublish ke host (nginx yang jadi pintu masuk).
EXPOSE 3100
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD curl -fsS http://127.0.0.1:3100/login || exit 1
CMD ["npm", "start", "--", "-H", "0.0.0.0", "-p", "3100"]
