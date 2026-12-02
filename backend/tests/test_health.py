"""Smoke test for the skeleton's only implemented API endpoint."""

from fastapi.testclient import TestClient

from backend.app.main import app


def test_health() -> None:
    """The skeleton reports liveness without external services or LLM keys."""
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "state_version": 0}
