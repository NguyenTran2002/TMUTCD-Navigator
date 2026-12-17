"""The HTTP API. Every route lives under /api, which the web container proxies here."""

from fastapi import APIRouter, FastAPI

from tmutcd_navigator import __version__


def create_app() -> FastAPI:
    """Build the API. Run with: uvicorn --factory tmutcd_navigator.api.app:create_app"""
    app = FastAPI(
        title="TMUTCD Navigator",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    router = APIRouter(prefix="/api")

    @router.get("/health")
    def health() -> dict[str, str]:
        """Liveness check: the API is up, and which version it runs."""
        return {"status": "ok", "version": __version__}

    app.include_router(router)
    return app
