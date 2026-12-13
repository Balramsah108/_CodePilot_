from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODEPILOT_", env_file=ROOT / ".env", extra="ignore"
    )

    gemini_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="GEMINI_API_KEY")
    github_token: SecretStr = SecretStr("")
    chat_model: str = "gemini-flash-latest"
    embedding_model: str = "gemini-embedding-001"
    data_dir: Path = Path(".codepilot")
    max_attempts: int = Field(default=3, ge=1, le=5)
    test_image: str = "codepilot-pytest:local"
    node_test_image: str = "node:24-bookworm-slim"
    test_timeout: int = Field(default=90, ge=5, le=300)
    cors_origin: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
