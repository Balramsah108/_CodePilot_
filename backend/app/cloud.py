"""Serve the dashboard and API together behind a private Codespaces port."""

import os

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr

from .config import ROOT, Settings
from .main import create_app


def create_cloud_app() -> FastAPI:
    settings = Settings(
        _env_file=None,
        gemini_api_key=SecretStr(os.environ.get("CODEPILOT_GEMINI_API_KEY", "")),
        github_token=SecretStr(""),
    )
    app = create_app(settings)
    dashboard = StaticFiles(directory=ROOT / "frontend" / "dist", html=True)
    app.mount("/", dashboard, name="dashboard")
    return app
