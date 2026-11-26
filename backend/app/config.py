"""Pydantic v2 application configuration settings."""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class AppConfig(BaseSettings):
    """Authoritative application configuration."""
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "REALTOROS"
    environment: str = Field(default="development", description="Environment mode: development, staging, production")
    api_prefix: str = "/api/v1"
    host: str = "0.0.0.0"
    port: int = 8090
    debug: bool = False

    # JWT Authentication
    jwt_secret_key: str = "realtoros-dev-insecure-secret-key-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expiry_seconds: int = 3600

    # PostgreSQL DSN (Design only — live DB connections forbidden in D2)
    database_url: str = "postgresql+asyncpg://app_runtime:secret@localhost:5432/realtoros_db"
    database_pool_size: int = 10
    database_max_overflow: int = 5

    # AI Autonomy & Gating
    default_max_autonomy: str = "L4"
    enable_ai_execution: bool = True

    # Feature Flags
    enable_outbox_publisher: bool = False


_config: AppConfig = AppConfig()


def get_config() -> AppConfig:
    return _config
