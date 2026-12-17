"""The HTTP API. Every route lives under /api, which the web container proxies here."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from tmutcd_navigator import __version__
from tmutcd_navigator.api.chat_fake import fake_events
from tmutcd_navigator.api.contract import ChatRequest, ErrorEvent
from tmutcd_navigator.api.manual import manual_file, manual_response
from tmutcd_navigator.api.units import UnitStore

DATA_DIR_ENV = "TMUTCD_DATA_DIR"
CHAT_MODE_ENV = "CHAT_MODE"


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    """Build the API. Run with: uvicorn --factory tmutcd_navigator.api.app:create_app"""
    data_dir = (
        Path(data_dir) if data_dir is not None else Path(os.environ.get(DATA_DIR_ENV, "data"))
    )
    app = FastAPI(
        title="TMUTCD Navigator",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.data_dir = data_dir
    app.state.unit_store = None  # loaded on first use
    router = APIRouter(prefix="/api")

    def store() -> UnitStore:
        if app.state.unit_store is None:
            app.state.unit_store = UnitStore.load(data_dir)
        return app.state.unit_store

    @router.get("/health")
    def health() -> dict[str, str]:
        """Liveness check: the API is up, and which version it runs."""
        return {"status": "ok", "version": __version__}

    @router.post("/chat")
    async def chat(request: ChatRequest) -> StreamingResponse:
        """The chat: a stream of typed events (see api/contract.py), one per ``data:`` line."""
        mode = os.environ.get(CHAT_MODE_ENV, "fake")

        async def stream() -> AsyncIterator[str]:
            if mode == "fake":
                async for event in fake_events(request, store()):
                    yield f"data: {event.model_dump_json()}\n\n"
            else:
                error = ErrorEvent(type="error", message="Live chat is not available yet.")
                yield f"data: {error.model_dump_json()}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/manual.pdf")
    def manual() -> FileResponse:
        """The pinned manual PDF, with HTTP range requests."""
        path = manual_file(data_dir)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="the manual is not in the data dir")
        return manual_response(path)

    @router.get("/units/{unit_id}")
    def unit(unit_id: str) -> dict:
        """One resolved unit: label, text, page, spans."""
        payload = store().unit(unit_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="unknown unit")
        return payload

    app.include_router(router)
    return app
