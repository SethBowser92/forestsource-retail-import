"""Configuration management using Pydantic Settings."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    All settings can be set via environment variables with the FS_RETAIL_ prefix.

    Example:
        export FS_RETAIL_DATABASE_URL=postgresql://user:pass@host:5432/db
        export FS_RETAIL_LOG_LEVEL=DEBUG
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="FS_RETAIL_",
        extra="ignore",
    )

    # Database connection
    database_url: str = "postgresql://postgres:postgres@localhost:5432/postgres"
    database_schema: str = "fsmd"

    # Logging
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance.

    Returns:
        Settings instance loaded from environment variables and .env file.
    """
    return Settings()
