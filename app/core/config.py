"""Core configuration for the PDF extraction microservice.

Uses pydantic-settings to load from environment variables following Twelve‑Factor principles.
"""

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal

class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    All defaults can be overridden via environment variables. For example:
    LOG_LEVEL=DEBUG uv run uvicorn app.main:app
    """

    # Server
    PORT: int = 80
    LOG_LEVEL: str = "INFO"

    # New extraction concurrency settings (used by the /extract endpoint)
    # Valores por defecto alineados con docker-compose.yml para dev/prod parity.
    extract_concurrency: int = 3
    extract_queue_timeout: float = 10.0
    extract_max_queue: int = 8
    extract_cache_size: int = 32

    # PDF limits
    PDF_MAX_FILE_SIZE_MB: int = 50

    # Internal endpoints
    INTERNAL_TOKEN: str = ""

    # Lifecycle
    SHUTDOWN_DRAIN_TIMEOUT: float = 25.0
    READY_CHECK_TIMEOUT: float = 1.0

    # Trace buffer
    TRACE_BUFFER_SIZE: int = 200

    # Cache backend
    EXTRACT_CACHE_BACKEND: Literal["local", "redis", "none"] = "local"
    EXTRACT_CACHE_TTL: float = 3600.0
    EXTRACT_CACHE_MAX_BYTES: int = 268435456
    REDIS_URL: str = ""
    REDIS_CONNECT_TIMEOUT: float = 0.1
    REDIS_TIMEOUT: float = 0.1
    REDIS_FAILURE_COOLDOWN: float = 30.0

    @model_validator(mode="after")
    def _validate_redis_url(self) -> "Settings":
        if self.EXTRACT_CACHE_BACKEND == "redis" and not self.REDIS_URL:
            raise ValueError("REDIS_URL is required when EXTRACT_CACHE_BACKEND=redis")
        return self

    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)