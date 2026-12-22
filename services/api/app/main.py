"""FastAPI application entrypoint for Twiggy Genie."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.routes import (
    addresses_router,
    auth_router,
    cart_router,
    orders_router,
    profile_router,
    restaurants_router,
)
from app.core.config import Settings, get_settings
from app.db.session import dispose_default_engine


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

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        dispose_default_engine()

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Foundation service for the Twiggy Genie food commerce platform.",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings

    # CORS stays intentionally narrow: only methods and headers required by
    # /health, /api/auth/*, /api/profile, /api/addresses, /api/restaurants, and /api/cart.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(addresses_router)
    application.include_router(restaurants_router)
    application.include_router(cart_router)
    application.include_router(orders_router)

    # Strip raw request `input` values from FastAPI 422 responses so passwords
    # and other sensitive fields are never echoed back on validation errors.
    @application.exception_handler(RequestValidationError)
    async def sanitized_validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        sanitized_errors = [
            {key: value for key, value in err.items() if key != "input"} for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": jsonable_encoder(sanitized_errors)},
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
