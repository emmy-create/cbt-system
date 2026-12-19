"""FastAPI application entrypoint for the CBT System."""

from contextlib import asynccontextmanager
import logging
import time

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker
import uvicorn

from server.app.config import Settings, get_jwt_secret, get_settings
from server.app.db import create_db_engine, engine as default_engine, init_db
from server.app.exam_engine import ExamSessionManager
from server.app.logging_setup import configure_logging
from server.app.routes_admin import router as admin_router
from server.app.routes_admin_manage import router as admin_manage_router
from server.app.routes_auth import LoginRateLimiter, router as auth_router
from server.app.routes_branding import router as branding_router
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

    manager = exam_manager or ExamSessionManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            manager.flush_all(session_factory)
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
    application.state.login_rate_limiter = rate_limiter or LoginRateLimiter()
    application.state.exam_manager = manager

    @application.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        http_logger.info(
            "%s %s -> %s (%.1f ms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
        return response

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app": "cbt", "version": "0.0.1"}

    application.include_router(branding_router)
    application.include_router(auth_router)
    application.include_router(admin_router)
    application.include_router(admin_manage_router)
    application.include_router(tutor_router)
    application.include_router(student_router)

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
