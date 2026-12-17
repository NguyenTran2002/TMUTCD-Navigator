from fastapi.testclient import TestClient

from tmutcd_navigator import __version__
from tmutcd_navigator.api.app import create_app


def test_health_reports_ok_and_version():
    client = TestClient(create_app())

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_unknown_api_path_is_404():
    client = TestClient(create_app())

    assert client.get("/api/nope").status_code == 404
