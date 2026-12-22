"""Centralized, environment-backed application configuration."""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve services/api/.env relative to this file so configuration loads
# consistently whether uvicorn is started from the repo root or services/api/.
_SERVICE_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_ENV_FILE = _SERVICE_ROOT / ".env"

EnvironmentName = Literal["development", "test", "staging", "production"]


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=_DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="Twiggy Genie API", min_length=1)
    service_name: str = Field(default="twiggy-genie-api", min_length=1)
    app_env: EnvironmentName = "development"
    app_version: str = Field(default="0.1.0", min_length=1)
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Database configuration is optional at import time so GET /health and unit tests
    # can run without a live PostgreSQL server. No credentials are hardcoded here.
    database_url: str | None = None
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=120)
    db_pool_recycle: int = Field(default=1800, ge=60, le=86400)
    db_echo: bool = False
    # Authentication / JWT settings. Secret is optional at import time for dev/test
    # health checks, but staging/production fail fast if JWT_SECRET_KEY is missing or weak.
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = Field(default="twiggy-genie-api", min_length=1, max_length=128)
    jwt_audience: str = Field(default="twiggy-genie-client", min_length=1, max_length=128)
    jwt_access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    # Average straight-line delivery speed (km/h) used by the Haversine ETA engine.
    delivery_avg_speed_kmh: float = Field(default=25.0, gt=0.0, le=120.0)
    # Single-use order confirmation expiration window (Phase 15).
    order_confirmation_ttl_minutes: int = Field(default=5, ge=1, le=60)
    # Official MCP Streamable HTTP transport settings (Phase 12 foundation).
    mcp_enabled: bool = True
    mcp_path: str = Field(
        default="/mcp",
        min_length=2,
        max_length=64,
        pattern=r"^/[A-Za-z0-9/_-]*[A-Za-z0-9_-]$",
    )
    mcp_stateless_http: bool = True
    mcp_json_response: bool = True
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*"
    mcp_allowed_origins: str = ""

    @property
    def cors_origins_list(self) -> list[str]:
        """Return parsed CORS origins with whitespace and empty entries removed."""
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @property
    def mcp_allowed_hosts_list(self) -> list[str]:
        """Return parsed Host header patterns permitted by MCP DNS rebinding protection."""
        return [host.strip() for host in self.mcp_allowed_hosts.split(",") if host.strip()]

    @property
    def mcp_allowed_origins_list(self) -> list[str]:
        """Return allowed Origin values for MCP transport, defaulting to CORS origins."""
        if self.mcp_allowed_origins.strip():
            return [
                origin.strip() for origin in self.mcp_allowed_origins.split(",") if origin.strip()
            ]
        return self.cors_origins_list

    @model_validator(mode="after")
    def validate_cors_origins(self) -> Settings:
        """Prevent wildcard or malformed CORS origins from reaching deployment."""
        origins = self.cors_origins_list
        if not origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must define at least one origin.")

        for origin in origins:
            if origin == "*":
                if self.app_env in {"staging", "production"}:
                    raise ValueError(
                        "Wildcard CORS origin '*' is not permitted in staging or production."
                    )
                continue
            if not origin.startswith(("http://", "https://")):
                raise ValueError(
                    f"Invalid CORS origin '{origin}': must start with http:// or https://."
                )

        return self

    @model_validator(mode="after")
    def validate_jwt_settings(self) -> Settings:
        """Fail safely if production JWT secrets are missing or any provided secret is weak."""
        if self.jwt_secret_key is None:
            if self.app_env in {"staging", "production"}:
                raise ValueError("JWT_SECRET_KEY must be configured in staging and production.")
            return self

        raw_secret = self.jwt_secret_key.get_secret_value()
        if not raw_secret.strip() or len(raw_secret) < 32:
            raise ValueError("JWT_SECRET_KEY must be a non-blank string of at least 32 characters.")
        return self

    @model_validator(mode="after")
    def validate_delivery_settings(self) -> Settings:
        """Ensure delivery speed is a finite positive number (never NaN/Inf)."""
        if not math.isfinite(self.delivery_avg_speed_kmh) or self.delivery_avg_speed_kmh <= 0:
            raise ValueError("DELIVERY_AVG_SPEED_KMH must be a finite positive number.")
        return self

    @model_validator(mode="after")
    def validate_mcp_settings(self) -> Settings:
        """Ensure MCP transport security host allowlist is explicit and safe."""
        if "//" in self.mcp_path:
            raise ValueError("MCP_PATH must not contain consecutive slashes.")
        hosts = self.mcp_allowed_hosts_list
        if not hosts:
            raise ValueError("MCP_ALLOWED_HOSTS must define at least one host pattern.")
        if self.app_env in {"staging", "production"} and "*" in hosts:
            raise ValueError("Wildcard MCP_ALLOWED_HOSTS '*' is not permitted in production.")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance validated once per process."""
    return Settings()
