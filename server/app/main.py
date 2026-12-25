"""FastAPI application entrypoint for the CBT System."""

import asyncio
from contextlib import asynccontextmanager
import logging
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker
import uvicorn

from server.app.backups import run_daily_backup_if_due
from server.app.config import (
    Settings,
    derive_server_code,
    get_jwt_secret,
    get_or_create_server_id,
    get_settings,
)
from server.app.db import create_db_engine, engine as default_engine, init_db
from server.app.discovery import DiscoveryBroadcaster
from server.app.exam_engine import ExamSessionManager
from server.app.logging_setup import configure_logging
from server.app.routes_admin import router as admin_router
from server.app.routes_admin_manage import router as admin_manage_router
from server.app.routes_admin_reports import router as admin_reports_router
from server.app.routes_auth import LoginRateLimiter, router as auth_router
from server.app.routes_backups import router as backups_router
from server.app.routes_branding import router as branding_router
from server.app.routes_client import router as client_router
from server.app.routes_collector import (
    COLLECTOR_RATE_LIMIT_MAX,
    COLLECTOR_RATE_LIMIT_WINDOW_SECONDS,
    router as collector_router,
)
from server.app.routes_licensing import router as licensing_router
from server.app.routes_monitor import router as monitor_router
from server.app.routes_network_assist import router as network_assist_router
from server.app.routes_owner import router as owner_router
from server.app.routes_question_images import router as question_images_router
from server.app.routes_student import router as student_router
from server.app.routes_tutor import router as tutor_router


def create_app(
    settings: Settings | None = None,
    *,
    rate_limiter: LoginRateLimiter | None = None,
    exam_manager: ExamSessionManager | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.logs_dir)
    http_logger = logging.getLogger("cbt.http")

    owns_engine = settings is not None
    db_engine = create_db_engine(cfg) if owns_engine else default_engine
    init_db(db_engine)
    session_factory = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False, future=True
    )
    jwt_secret = get_jwt_secret(cfg)
    server_id = get_or_create_server_id(cfg)
    server_code = derive_server_code(server_id)
    broadcaster = (
        DiscoveryBroadcaster(
            server_id=server_id,
            server_code=server_code,
            http_port=cfg.port,
            broadcast_port=cfg.discovery_port,
            mdns_name=cfg.mdns_name,
        )
        if cfg.discovery_enabled
        else None
    )

    manager = exam_manager or ExamSessionManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()
        if broadcaster is not None:
            broadcaster.start()

        async def _heartbeat_flush_loop() -> None:
            interval = max(1.0, float(manager.flush_interval))
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    try:
                        await asyncio.to_thread(manager.flush_all, session_factory)
                    except Exception:
                        http_logger.exception("Batched heartbeat flush failed")

        async def _daily_backup_loop() -> None:
            # Check once shortly after startup, then hourly.
            if not owns_engine:
                try:
                    await asyncio.to_thread(run_daily_backup_if_due, session_factory, cfg)
                except Exception:
                    http_logger.exception("Daily backup check failed")
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=3600.0)
                except asyncio.TimeoutError:
                    try:
                        await asyncio.to_thread(run_daily_backup_if_due, session_factory, cfg)
                    except Exception:
                        http_logger.exception("Scheduled daily backup failed")

        flush_task = asyncio.create_task(_heartbeat_flush_loop())
        backup_task = asyncio.create_task(_daily_backup_loop())
        try:
            yield
        finally:
            if broadcaster is not None:
                broadcaster.stop()
            stop_event.set()
            flush_task.cancel()
            backup_task.cancel()
            for task in (flush_task, backup_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            try:
                manager.flush_all(session_factory)
            except Exception:
                http_logger.exception("Final heartbeat flush failed on shutdown")
            if owns_engine:
                db_engine.dispose()

    application = FastAPI(
        title="CBT System",
        version="0.0.1",
        docs_url="/docs" if cfg.dev else None,
        redoc_url="/redoc" if cfg.dev else None,
        openapi_url="/openapi.json" if cfg.dev else None,
        lifespan=lifespan,
    )

    application.state.settings = cfg
    application.state.db_engine = db_engine
    application.state.session_factory = session_factory
    application.state.jwt_secret = jwt_secret
    application.state.server_id = server_id
    application.state.server_code = server_code
    application.state.discovery_broadcaster = broadcaster
    application.state.login_rate_limiter = rate_limiter or LoginRateLimiter()
    application.state.student_fail_rate_limiter = LoginRateLimiter(
        max_attempts=10, window_seconds=60
    )
    application.state.collector_rate_limiter = LoginRateLimiter(
        max_attempts=COLLECTOR_RATE_LIMIT_MAX,
        window_seconds=COLLECTOR_RATE_LIMIT_WINDOW_SECONDS,
    )
    application.state.exam_manager = manager
    application.state.recent_clients = {}

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        http_logger.exception(
            "Unhandled error on %s %s: %s",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "An unexpected server error occurred."},
        )

    @application.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.perf_counter()
        path = request.url.path
        if path not in {"/health", "/api/server/status"} and request.client and request.client.host:
            application.state.recent_clients[request.client.host] = time.monotonic()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        http_logger.info(
            "%s %s -> %s (%.1f ms)",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )
        return response

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app": "cbt", "version": "0.0.1"}

    @application.get("/api/server/status")
    def server_status() -> dict[str, object]:
        cutoff = time.monotonic() - 60.0
        clients = application.state.recent_clients
        stale = [ip for ip, ts in clients.items() if ts < cutoff]
        for ip in stale:
            clients.pop(ip, None)
        return {
            "status": "ok",
            "dev": cfg.dev,
            "connected_clients": len(clients),
        }

    application.include_router(branding_router)
    application.include_router(client_router)
    application.include_router(auth_router)
    application.include_router(admin_router)
    application.include_router(admin_manage_router)
    application.include_router(admin_reports_router)
    application.include_router(backups_router)
    application.include_router(licensing_router)
    application.include_router(owner_router)
    application.include_router(tutor_router)
    application.include_router(question_images_router)
    application.include_router(monitor_router)
    application.include_router(network_assist_router)
    application.include_router(collector_router)
    application.include_router(student_router)

    @application.get("/", include_in_schema=False)
    @application.get("/index.html", include_in_schema=False)
    def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/auth/login.html", status_code=302)

    @application.get("/__dev/preview", include_in_schema=False)
    def dev_preview():
        if not cfg.dev:
            raise HTTPException(status_code=404, detail="Not found")
        preview_path = cfg.web_dir / "preview.html"
        if not preview_path.is_file():
            raise HTTPException(status_code=404, detail="Preview page not found")
        return FileResponse(path=preview_path, media_type="text/html")

    if cfg.web_dir.exists():
        application.mount(
            "/",
            StaticFiles(directory=str(cfg.web_dir), html=True),
            name="web",
        )

    return application


app = create_app()


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "server.app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.dev,
    )
