import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from admin.api.audit import router as audit_router
from admin.api.auth import router as auth_router
from admin.api.canva import router as canva_router
from admin.api.events import router as events_router
from admin.api.health import router as health_router
from admin.api.internal import router as internal_router
from admin.api.notifications import router as notifications_router
from admin.api.rbac import router as rbac_router
from admin.api.stream import router as stream_router
from admin.api.telegram import router as telegram_router
from admin.api.users import router as users_router
from core.canva_client import CanvaServiceError
from core.config import settings
from core.database import SessionLocal, init_db
from core.events import cleanup_old_nonces, poll_canva_events_once
from core.notifications import init_default_notification_settings
from core.rbac import seed_rbac

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("admin_api")


async def event_poller_task():
    logger.info("Started background event poller task")
    while True:
        try:
            await poll_canva_events_once()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"Error in background event poller: {e}")
        await asyncio.sleep(settings.EVENT_POLL_SECONDS)


async def maintenance_task():
    logger.info("Started background maintenance task (nonce cleanup, health poll)")
    while True:
        try:
            db = SessionLocal()
            try:
                cleanup_old_nonces(db, max_age_seconds=600)
            finally:
                db.close()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"Error in background maintenance task: {e}")
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Startup: DB init and seed defaults
    logger.info("Initializing database and tables...")
    init_db()
    db = SessionLocal()
    try:
        seed_rbac(db)
        init_default_notification_settings(db)
    finally:
        db.close()

    # 2. Start background worker loops
    tasks: list[asyncio.Task] = []
    task1 = asyncio.create_task(event_poller_task())
    task2 = asyncio.create_task(maintenance_task())
    tasks.extend([task1, task2])

    yield

    # 3. Shutdown: Clean up tasks
    logger.info("Shutting down background tasks...")
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)



app = FastAPI(
    title="VietHa Canva Admin API (BFF)",
    version="1.0.0",
    description="Lớp Admin BFF và Cầu nối Canva Service cho VietHa Premium Shop",
    docs_url="/api/docs" if settings.is_dev else None,
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


# Exception handler for CanvaServiceError (maps error to {code, message, detail})
@app.exception_handler(CanvaServiceError)
async def canva_service_error_handler(request: Request, exc: CanvaServiceError):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.code,
            "message": exc.message,
            "detail": exc.detail,
        },
    )


# Exception handler for HTTPException (ensures uniform JSON error schema)
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    code = f"http_{exc.status_code}"
    message = str(exc.detail) if isinstance(exc.detail, str) else "Request error"
    detail = exc.detail if not isinstance(exc.detail, str) else None

    # Handle dictionary detail
    if isinstance(exc.detail, dict):
        code = exc.detail.get("code", code)
        message = exc.detail.get("message", message)
        detail = exc.detail.get("detail", detail)

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": code,
            "message": message,
            "detail": detail,
        },
    )


# Exception handler for RequestValidationError
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "code": "validation_error",
            "message": "Dữ liệu yêu cầu không hợp lệ",
            "detail": exc.errors(),
        },
    )


# Include API Routers under /api/*
api_prefix = "/api"
app.include_router(auth_router, prefix=api_prefix)
app.include_router(users_router, prefix=api_prefix)
app.include_router(rbac_router, prefix=api_prefix)
app.include_router(canva_router, prefix=api_prefix)
app.include_router(audit_router, prefix=api_prefix)
app.include_router(events_router, prefix=api_prefix)
app.include_router(notifications_router, prefix=api_prefix)
app.include_router(telegram_router, prefix=api_prefix)
app.include_router(stream_router, prefix=api_prefix)
app.include_router(health_router, prefix=api_prefix)

# Include Internal Routers
app.include_router(internal_router)
