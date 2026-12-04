"""Entry point FastAPI JOGO-MON.

Lifespan menyiapkan DB (create_all) + seed admin, lalu menyalakan scheduler
polling kalau `POLLING_ENABLED=true`. Router REST digabung di `app.api.v1`
(prefix `/api`); WebSocket dimount di root `/ws`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.api.websocket import router as ws_router
from app.config import settings
from app.database import async_session, close_db, init_db
from app.services.auth import seed_admin

logger = logging.getLogger(__name__)
logging.basicConfig(level=settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    async with async_session() as db:
        await seed_admin(db)

    polling_task: asyncio.Task[None] | None = None
    if settings.polling_enabled:
        from app.collector.scheduler import run_polling_loop

        polling_task = asyncio.create_task(run_polling_loop(), name="polling-loop")
        logger.info("Scheduler polling dinyalakan")
    else:
        logger.info("Scheduler polling dimatikan (POLLING_ENABLED=false)")

    # Loop penamaan otomatis ONU — selalu jalan, tapi idle kalau saklar di
    # Settings mati (default). Siklus live berjalan sebagai subprocess.
    from app.collector.scheduler import run_auto_naming_loop

    auto_naming_task = asyncio.create_task(
        run_auto_naming_loop(), name="auto-naming-loop"
    )
    logger.info("Loop auto-naming dinyalakan")

    # Loop watchlist "Sinyal Melemah" — selalu jalan, siklus live tiap 6 jam
    # sebagai subprocess (di luar siklus polling). Bukan prediksi LOS.
    from app.collector.scheduler import run_prediction_loop

    prediction_task = asyncio.create_task(
        run_prediction_loop(), name="prediction-loop"
    )
    logger.info("Loop Sinyal Melemah dinyalakan")

    # Loop pruning ONU otomatis — selalu jalan, tapi default dry-run
    # saja (ONU_PRUNE_AUTO_APPLY=false); DELETE terjadwal hanya aktif
    # setelah user menyetujui apply pertama dan flag itu dinyalakan.
    from app.collector.scheduler import run_pruning_loop

    pruning_task = asyncio.create_task(
        run_pruning_loop(), name="pruning-loop"
    )
    logger.info("Loop pruning ONU dinyalakan")
    # Loop rekonsiliasi nama ONU dari web perangkat — selalu jalan, tapi
    # default dry-run saja (ONU_NAME_RECON_AUTO_APPLY=false); UPDATE
    # terjadwal hanya aktif setelah user menyetujui apply pertama dan
    # flag itu dinyalakan.
    from app.collector.scheduler import run_name_recon_loop

    name_recon_task = asyncio.create_task(
        run_name_recon_loop(), name="name-recon-loop"
    )
    logger.info("Loop rekonsiliasi nama dinyalakan")


    try:
        yield
    finally:
        if name_recon_task is not None:
            from app.collector.scheduler import stop_name_recon

            await stop_name_recon()
            name_recon_task.cancel()
            with suppress(asyncio.CancelledError):
                await name_recon_task
        if pruning_task is not None:
            from app.collector.scheduler import stop_pruning

            await stop_pruning()
            pruning_task.cancel()
            with suppress(asyncio.CancelledError):
                await pruning_task
        if prediction_task is not None:
            from app.collector.scheduler import stop_prediction

            await stop_prediction()
            prediction_task.cancel()
            with suppress(asyncio.CancelledError):
                await prediction_task
        if auto_naming_task is not None:
            from app.collector.scheduler import stop_auto_naming

            await stop_auto_naming()
            auto_naming_task.cancel()
            with suppress(asyncio.CancelledError):
                await auto_naming_task
        if polling_task is not None:
            from app.collector.scheduler import stop_polling

            await stop_polling()
            polling_task.cancel()
            with suppress(asyncio.CancelledError):
                await polling_task
        await close_db()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(ws_router)


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}
