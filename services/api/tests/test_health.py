"""Tests for FastAPI application initialization and the /health endpoint."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import app, create_app


def test_app_initializes_with_expected_metadata() -> None:
    """Application factory returns a configured FastAPI instance."""
    settings = Settings(app_env="test")
    instance = create_app(settings=settings)

    assert isinstance(instance, FastAPI)
    assert instance.title == settings.app_name
    assert instance.version == settings.app_version


def test_health_endpoint_returns_ok() -> None:
    """GET /health responds with HTTP 200 and the expected service payload."""
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "twiggy-genie-api",
    }


def test_health_endpoint_response_structure() -> None:
    """GET /health returns strictly the documented response keys and types."""
    client = TestClient(app)
    payload = client.get("/health").json()

    assert isinstance(payload, dict)
    assert set(payload.keys()) == {"status", "service"}
    assert isinstance(payload["status"], str)
    assert isinstance(payload["service"], str)


def test_health_endpoint_accessible_without_authentication() -> None:
    """GET /health remains available without any Authorization header."""
    client = TestClient(app)
    response = client.get("/health", headers={})

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_production_rejects_wildcard_cors_origin() -> None:
    """Security invariant: production rejects wildcard '*' CORS origins."""
    with pytest.raises(ValidationError, match="Wildcard CORS origin"):
        Settings(app_env="production", cors_allowed_origins="*")


def test_production_disables_openapi_docs() -> None:
    """Interactive API documentation routes are disabled in production."""
    prod_settings = Settings(
        app_env="production",
        cors_allowed_origins="https://twiggy-genie.example.com",
        jwt_secret_key="test-only-production-jwt-secret-key-32+chars!",
    )
    prod_app = create_app(settings=prod_settings)

    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None
