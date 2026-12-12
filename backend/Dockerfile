# JOGO-MON / Pantau — backend (FastAPI)
# Build: docker build -f backend/Dockerfile -t pantau-backend ./backend
# Normalnya dijalankan via docker-compose.yml di root repo.
#
# Python 3.12 — sama seperti venv produksi (3.12.3).
# Multi-stage: builder meng-compile dependensi, runtime hanya membawa
# hasil install (image lebih kecil, tanpa toolchain).

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Toolchain untuk package yang perlu compile (uvicorn[standard] dsb.).
# Kebanyakan dependensi memakai wheel, tapi ini pengaman kalau ada
# yang harus di-compile dari source.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt .
# Install ke venv terpisah supaya bisa dicopy utuh ke stage runtime.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# curl untuk healthcheck; postgresql-client untuk pg_isready
# (dipakai entrypoint.sh menunggu Postgres siap).
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Salin per direktori (COPY dir ke dest tanpa nama dir akan
# menyalin ISINYA saja — jadi sebutkan nama dir tujuan eksplisit).
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY scripts ./scripts
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Backend TIDAK dipublish ke host (hanya nginx + frontend yang bicara
# dengannya lewat jaringan internal compose). Port 8100 internal.
EXPOSE 8100

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD curl -fsS http://127.0.0.1:8100/health || exit 1

ENTRYPOINT ["/entrypoint.sh"]
