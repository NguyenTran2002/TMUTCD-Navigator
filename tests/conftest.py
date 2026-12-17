from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"


@pytest.fixture(scope="session")
def manual_path() -> Path:
    """The pinned manual; tests that use it are marked needs_manual and skip when it is absent."""
    if not MANUAL.is_file():
        pytest.skip("the manual is not in data/manual/ (make fetch-manual)")
    return MANUAL


@pytest.fixture(scope="session")
def manual_pdf(manual_path):
    """The manual opened with PyMuPDF, shared by every test in the session."""
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open(manual_path)
    yield doc
    doc.close()
