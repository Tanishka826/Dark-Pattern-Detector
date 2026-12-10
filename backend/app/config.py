from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DPD_", env_file=".env", extra="ignore")

    app_env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: str = "http://127.0.0.1:8000,http://localhost:8000"
    dataset_path: Path = Path("data/smoke_test/illustrative_smoke_test.csv")
    model_dir: Path = Path("models")

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value != "127.0.0.1":
            raise ValueError("DPD_HOST must be 127.0.0.1: this service must never listen on a non-loopback address")
        return value

    @field_validator("port")
    @classmethod
    def _unprivileged_port(cls, value: int) -> int:
        if not 1024 <= value <= 65535:
            raise ValueError("DPD_PORT must be between 1024 and 65535")
        return value

    @field_validator("dataset_path", "model_dir")
    @classmethod
    def _resolve_against_project_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
