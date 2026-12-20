import sys
from pathlib import Path

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.print_gateway_ws import print_gateway_ws
from app.api.v1.router import api_router
from app.config import get_settings
from app.core.exceptions import AppError
from app.core.regos_api import close_regos_http_session
from app.database import async_session_factory, init_db
from app.services.permissions import seed_permissions
from app.core.regos_oauth import regos_oauth_configured, regos_oauth_service
from app.services.scheduled_tasks import (
    exchange_rate_sync_loop,
    out_of_stock_cleanup_loop,
    partner_balance_notify_loop,
    receipt_share_cleanup_loop,
)
from app.services.verification import clean_verification_data
from app.services import telegram as telegram_service

logger = logging.getLogger("regos.backend")


async def _verification_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            async with async_session_factory() as session:
                await clean_verification_data(session)
                await session.commit()
        except Exception:
            logger.warning("Verification cleanup failed", exc_info=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    async with async_session_factory() as session:
        await seed_permissions(session)
        from app.services.platform_admin import bootstrap_platform_admin

        await bootstrap_platform_admin(session)
        await session.commit()
    try:
        async with async_session_factory() as session:
            await telegram_service.sync_all_bot_webhooks(session)
            from app.services import partner_telegram as partner_telegram_service

            await partner_telegram_service.sync_all_bot_webhooks(session)
    except Exception:
        logger.warning("Telegram webhook startup sync failed", exc_info=True)
    if regos_oauth_configured():
        try:
            await regos_oauth_service.acquire_access_token(force=True)
        except Exception:
            logger.warning("Regos OAuth startup token acquisition failed", exc_info=True)
    verification_cleanup_task = asyncio.create_task(_verification_cleanup_loop())
    out_of_stock_cleanup_task = asyncio.create_task(out_of_stock_cleanup_loop())
    receipt_share_cleanup_task = asyncio.create_task(receipt_share_cleanup_loop())
    exchange_rate_sync_task = asyncio.create_task(exchange_rate_sync_loop())
    partner_balance_notify_task = asyncio.create_task(partner_balance_notify_loop())
    yield
    verification_cleanup_task.cancel()
    out_of_stock_cleanup_task.cancel()
    receipt_share_cleanup_task.cancel()
    exchange_rate_sync_task.cancel()
    partner_balance_notify_task.cancel()
    for task in (
        verification_cleanup_task,
        out_of_stock_cleanup_task,
        receipt_share_cleanup_task,
        exchange_rate_sync_task,
        partner_balance_notify_task,
    ):
        try:
            await task
        except asyncio.CancelledError:
            pass
    await close_regos_http_session()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Regos Wholesale API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail["detail"], "code": exc.code},
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(api_router, prefix="/api/v1")
    app.add_api_websocket_route("/print-gateway/ws", print_gateway_ws)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)