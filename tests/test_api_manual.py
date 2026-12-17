"""GET /api/manual.pdf: the pinned PDF with HTTP range requests, 404 when absent."""

import pytest
from fastapi.testclient import TestClient

from tmutcd_navigator.api.app import create_app
from tmutcd_navigator.api.manual import MANUAL_NAME


def _tiny_pdf() -> bytes:
    """A valid one-page PDF, just big enough to be cut with a range request."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    out += trailer.encode()
    return bytes(out)


@pytest.fixture
def manual_app(tmp_path, monkeypatch):
    pdf = _tiny_pdf()
    data_dir = tmp_path / "data"
    (data_dir / "manual").mkdir(parents=True)
    (data_dir / "manual" / MANUAL_NAME).write_bytes(pdf)
    monkeypatch.setenv("TMUTCD_DATA_DIR", str(data_dir))
    return create_app(), pdf


def test_range_request_gets_206_and_exactly_that_many_bytes(manual_app):
    app, pdf = manual_app

    response = TestClient(app).get("/api/manual.pdf", headers={"Range": "bytes=0-99"})

    assert response.status_code == 206
    assert len(response.content) == 100
    assert response.content == pdf[:100]
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == f"bytes 0-99/{len(pdf)}"


def test_later_range_request(manual_app):
    app, pdf = manual_app

    response = TestClient(app).get("/api/manual.pdf", headers={"Range": "bytes=200-299"})

    assert response.status_code == 206
    assert response.content == pdf[200:300]


def test_full_request_gets_the_whole_pdf(manual_app):
    app, pdf = manual_app

    response = TestClient(app).get("/api/manual.pdf")

    assert response.status_code == 200
    assert response.content == pdf


def test_missing_manual_is_404(tmp_path, monkeypatch):
    monkeypatch.setenv("TMUTCD_DATA_DIR", str(tmp_path / "absent"))

    assert TestClient(create_app()).get("/api/manual.pdf").status_code == 404
