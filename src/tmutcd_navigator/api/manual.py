"""The pinned manual PDF, served with HTTP range requests for the pdf.js viewer."""

from pathlib import Path

from starlette.responses import FileResponse

MANUAL_NAME = "tmutcd-revision-1-2026-10-12.pdf"


def manual_file(data_dir: str | Path) -> Path:
    """Where the pinned manual lives under a data dir."""
    return Path(data_dir) / "manual" / MANUAL_NAME


def manual_response(path: Path) -> FileResponse:
    """The manual as a PDF.

    This Starlette answers Range requests with 206 and a Content-Range header
    but never declares Accept-Ranges, so the header is set here.
    """
    return FileResponse(path, media_type="application/pdf", headers={"Accept-Ranges": "bytes"})
