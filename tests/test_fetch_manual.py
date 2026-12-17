import hashlib
import importlib.util
from pathlib import Path

import httpx
import pytest

_spec = importlib.util.spec_from_file_location(
    "fetch_manual", Path(__file__).resolve().parents[1] / "tools" / "fetch_manual.py"
)
fetch_manual_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_manual_module)

fetch_manual = fetch_manual_module.fetch_manual
ManualError = fetch_manual_module.ManualError

GOOD = b"%PDF-1.7 pretend manual"
GOOD_SHA = hashlib.sha256(GOOD).hexdigest()


@pytest.fixture
def pin(monkeypatch):
    """Pin the tool to the small fake manual instead of the real 49.8 MB file."""
    monkeypatch.setattr(fetch_manual_module, "MANUAL_SHA256", GOOD_SHA)
    monkeypatch.setattr(fetch_manual_module, "MANUAL_SIZE", len(GOOD))


def client_serving(body: bytes, status: int = 200) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(status, content=body))
    )


def test_download_verifies_and_writes(pin, tmp_path):
    dest = tmp_path / "manual" / "tmutcd.pdf"

    result = fetch_manual(dest, client=client_serving(GOOD))

    assert result == dest
    assert dest.read_bytes() == GOOD


def test_bad_hash_leaves_no_file(pin, tmp_path):
    dest = tmp_path / "tmutcd.pdf"

    with pytest.raises(ManualError, match="SHA-256"):
        fetch_manual(dest, client=client_serving(b"%PDF tampered"))

    assert list(tmp_path.iterdir()) == []


def test_http_error_explains_from(pin, tmp_path):
    with pytest.raises(ManualError, match="FROM="):
        fetch_manual(tmp_path / "tmutcd.pdf", client=client_serving(b"denied", status=403))


def test_already_present_skips(pin, tmp_path):
    dest = tmp_path / "tmutcd.pdf"
    dest.write_bytes(GOOD)

    def refuse(_request):
        raise AssertionError("no request expected when the verified file is present")

    fetch_manual(dest, client=httpx.Client(transport=httpx.MockTransport(refuse)))

    assert dest.read_bytes() == GOOD


def test_copy_from_local_verifies(pin, tmp_path):
    source = tmp_path / "downloaded.pdf"
    source.write_bytes(GOOD)
    dest = tmp_path / "data" / "tmutcd.pdf"

    fetch_manual(dest, source=source)

    assert dest.read_bytes() == GOOD


def test_copy_from_wrong_local_file_fails(pin, tmp_path):
    source = tmp_path / "other.pdf"
    source.write_bytes(b"%PDF another edition")
    dest = tmp_path / "data" / "tmutcd.pdf"

    with pytest.raises(ManualError, match="SHA-256"):
        fetch_manual(dest, source=source)

    assert not dest.exists()
