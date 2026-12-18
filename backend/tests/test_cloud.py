from fastapi.testclient import TestClient

from backend.app import cloud


def test_private_dashboard(monkeypatch, tmp_path):
    dist = tmp_path / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("CodePilot dashboard")
    (tmp_path / ".env").write_text("GEMINI_API_KEY=ignored")
    monkeypatch.setattr(cloud, "ROOT", tmp_path)
    monkeypatch.setenv("CODEPILOT_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_API_KEY", "unrelated-key")
    monkeypatch.setenv("CODEPILOT_GITHUB_TOKEN", "unused-token")
    monkeypatch.delenv("CODEPILOT_GEMINI_API_KEY", raising=False)
    task = {"repository": "https://github.com/org/repo", "bug": "Unexpected output", "auto_push": True}
    with TestClient(cloud.create_cloud_app()) as client:
        assert client.get("/").text == "CodePilot dashboard"
        assert client.get("/api/health").json() == {"status": "ok"}
        assert client.get("/api/tasks").json() == []
        for path in ["/.env", "/state/tasks.sqlite3", "/backend/app/cloud.py"]:
            assert client.get(path).status_code == 404
        assert "GEMINI_API_KEY" in client.post("/api/tasks", json=task).json()["detail"]
    monkeypatch.setenv("CODEPILOT_GEMINI_API_KEY", "fixture")
    with TestClient(cloud.create_cloud_app()) as client:
        response = client.post("/api/tasks", json=task)
        assert response.status_code == 503
        assert "CODEPILOT_GITHUB_TOKEN" in response.json()["detail"]
