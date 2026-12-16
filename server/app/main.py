"""FastAPI application entrypoint for the CBT System."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import uvicorn

from server.app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()

    application = FastAPI(
        title="CBT System",
        version="0.0.1",
        docs_url="/docs" if cfg.dev else None,
        redoc_url="/redoc" if cfg.dev else None,
        openapi_url="/openapi.json" if cfg.dev else None,
    )

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app": "cbt", "version": "0.0.1"}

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
