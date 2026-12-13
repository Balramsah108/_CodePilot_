from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import app


def test_health():
    assert TestClient(app).get("/api/health").json() == {"status": "ok"}


def test_settings(monkeypatch):
    monkeypatch.setenv("CODEPILOT_MAX_ATTEMPTS", "2")
    assert Settings(_env_file=None).max_attempts == 2
