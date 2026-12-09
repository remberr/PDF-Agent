import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.input_limits import InputLimitsMiddleware
from app.db.runtime import dispose_engine
from utils.embeddings import get_bge_embeddings
from app.services.session_store import (
    SESSION_CLEANUP_INTERVAL_SECONDS,
    cleanup_expired_sessions,
    init_session_store,
)
from utils.observability import (
    RequestContextMiddleware,
    configure_logging,
    log_event,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
FRONTEND_INDEX = FRONTEND_DIST / "index.html"
configure_logging()
logger = logging.getLogger(__name__)


def get_cors_origins() -> list[str]:
    configured_origins = os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173",
    )
    return [
        origin.strip()
        for origin in configured_origins.split(",")
        if origin.strip()
    ]


async def session_cleanup_loop():
    while True:
        await asyncio.sleep(SESSION_CLEANUP_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(cleanup_expired_sessions)
        except Exception:
            log_event(
                logger,
                logging.ERROR,
                "scheduled_session_cleanup_failed",
                exc_info=True,
            )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    cleanup_task = None
    started = time.monotonic()
    try:
        try:
            await asyncio.to_thread(init_session_store)
            preload = os.environ.get('PDF_AGENT_PRELOAD_EMBEDDINGS', '0').lower()
            if preload not in {'0', '1', 'false', 'true'}:
                raise ValueError('Invalid embedding startup setting.')
            if preload in {'1', 'true'}:
                await asyncio.to_thread(get_bge_embeddings)
            await asyncio.to_thread(cleanup_expired_sessions)
        except Exception:
            log_event(logger, logging.ERROR, 'startup_dependencies_failed', exc_info=True)
            raise RuntimeError('Application dependency initialization failed.') from None
        cleanup_task = asyncio.create_task(session_cleanup_loop())
        log_event(logger, logging.INFO, 'startup_dependencies_ready',
                  duration_ms=round((time.monotonic() - started) * 1000, 2))
        yield
    finally:
        if cleanup_task is not None:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
        await asyncio.to_thread(dispose_engine)


app = FastAPI(
    title="PDF Agent API",
    description=(
        "FastAPI backend for a LangGraph-based multi-agent PDF "
        "analysis system."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(InputLimitsMiddleware)
# Keep CORS outside input admission so 408/413/429 are readable by the UI.
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestContextMiddleware)

app.include_router(router)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, _error: Exception) -> JSONResponse:
    request_id = getattr(request.state, 'request_id', None)
    headers = {'Cache-Control': 'no-store'}
    if request_id:
        headers['X-Request-ID'] = request_id
    return JSONResponse({'detail': 'An unexpected server error occurred.'},
                        status_code=500, headers=headers)

if (FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="frontend-assets",
    )


@app.get("/", include_in_schema=False)
def frontend():
    if FRONTEND_INDEX.is_file():
        return FileResponse(FRONTEND_INDEX)

    return {
        "status": "ok",
        "service": "PDF Agent API",
        "frontend": "Run the Vite development server or build frontend/dist.",
    }
