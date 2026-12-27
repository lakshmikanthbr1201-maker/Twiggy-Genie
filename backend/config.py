"""Environment configuration shared by the API, Alembic and seed command."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from backend.inspect_dataset import DEFAULT_DATA_DIR


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXTRACTED_DATA_DIR = PROJECT_ROOT / "1797832421911-twiggy_genie_v1" / "twiggy_genie_v1"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: SecretStr
    data_dir: Path | None = None

    @property
    def seed_data_dir(self) -> Path:
        if self.data_dir is not None:
            return PROJECT_ROOT / self.data_dir
        if DEFAULT_DATA_DIR.is_dir():
            return DEFAULT_DATA_DIR
        return EXTRACTED_DATA_DIR


class WebSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    cors_allowed_origins: list[str] = Field(default_factory=list)
    render_external_hostname: str | None = None

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            try:
                url = urlsplit(origin)
                local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
                valid = (url.scheme == "https" or local) and url.hostname and not any((
                    url.username is not None, url.path, url.query, url.fragment, "*" in origin,
                    any(char.isspace() for char in origin), "\\" in origin,
                ))
                _ = url.port
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("CORS_ALLOWED_ORIGINS requires exact HTTPS origins or HTTP loopback origins.")
        return origins

class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    jwt_secret: SecretStr | None = None
    jwt_access_token_minutes: int = Field(default=30, ge=1, le=1440)

    @field_validator("jwt_secret")
    @classmethod
    def validate_signing_key(cls, key: SecretStr | None) -> SecretStr | None:
        if key is not None and len(key.get_secret_value().strip().encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET must contain at least 32 bytes.")
        return key


class OrderSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    order_confirmation_ttl_seconds: int = Field(default=300, ge=1, le=900)


class DeliverySettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    delivery_speed_kmh: float = Field(default=20, ge=1, le=150)
    delivery_route_multiplier: float = Field(default=1.3, ge=1, le=5)


class OrderSimulatorSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    order_simulator_accept_seconds: int = Field(default=5, ge=1, le=2_147_483_647)
    order_simulator_prepare_seconds: int = Field(default=10, ge=1, le=2_147_483_647)
    order_simulator_dispatch_seconds: int = Field(default=20, ge=1, le=2_147_483_647)
    order_simulator_deliver_seconds: int = Field(default=30, ge=1, le=2_147_483_647)


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    mcp_allowed_hosts: list[str] = Field(default_factory=lambda: [
        "localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*",
    ])
    mcp_allowed_origins: list[str] = Field(default_factory=lambda: [
        "http://localhost", "http://localhost:*", "http://127.0.0.1", "http://127.0.0.1:*",
        "http://[::1]", "http://[::1]:*",
    ])


class GenieSettings(BaseSettings):
    model_config = SettingsConfigDict(**{**Settings.model_config, "env_ignore_empty": True})

    genie_llm_base_url: str = "https://api.groq.com/openai/v1"
    genie_llm_api_key: SecretStr | None = None
    genie_model: str = ""
    genie_llm_timeout_seconds: float = Field(default=35, gt=0, le=60)
    genie_llm_retry_window_seconds: float = Field(default=8, ge=0, le=10)
    genie_mcp_timeout_seconds: float = Field(default=12, gt=0, le=30)
    genie_llm_token_parameter: Literal["max_completion_tokens", "max_tokens"] = "max_completion_tokens"
    genie_mcp_url: str | None = None


def postgres_url(value: SecretStr) -> URL:
    try:
        url = make_url(value.get_secret_value())
    except (ArgumentError, ValueError):
        raise ValueError("The database URL is invalid.") from None
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername != "postgresql+psycopg" or not url.database:
        raise ValueError("Use a PostgreSQL URL with an explicit database name.")
    return url
