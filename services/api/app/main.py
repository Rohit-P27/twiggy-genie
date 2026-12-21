"""FastAPI application entrypoint for Twiggy Genie."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.core.config import Settings, get_settings


class HealthResponse(BaseModel):
    """Structured response payload for the liveness health check."""

    status: Literal["ok"]
    service: str


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application instance.

    Using a factory function avoids global mutable configuration state and
    lets automated tests construct isolated app instances when needed.
    """
    resolved_settings = settings or get_settings()

    # Disable interactive OpenAPI UIs in production to reduce surface exposure.
    docs_enabled = resolved_settings.app_env != "production"

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Foundation service for the Twiggy Genie food commerce platform.",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    # Phase 01 only exposes the unauthenticated GET /health endpoint, so CORS
    # stays intentionally narrow. Future phases must widen methods/headers
    # explicitly when introducing authenticated commerce routes.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    @application.get(
        "/health",
        response_model=HealthResponse,
        tags=["system"],
        summary="Service health check",
    )
    def health_check() -> HealthResponse:
        """Report service liveness without requiring authentication."""
        return HealthResponse(
            status="ok",
            service=resolved_settings.service_name,
        )

    return application


app = create_app()
