"""Bearer JWT authentication adapter for the Twiggy Genie MCP endpoint.

Reuses Phase 04 JWT verification (``decode_access_token``) and database account
resolution (``UserRepository.get_by_id``) without duplicating crypto or user
lookup logic. Raw Authorization headers and tokens are never logged or echoed.
"""

from __future__ import annotations

import uuid

from starlette.responses import JSONResponse

from app.core.config import Settings
from app.core.security import InvalidTokenError, decode_access_token
from app.mcp.context import AuthenticatedMCPUser
from app.repositories import UserRepository

WWW_AUTHENTICATE_BEARER = "Bearer"


class MCPBearerAuthError(Exception):
    """Raised when an MCP HTTP request lacks valid bearer credentials."""

    def __init__(self, detail: str = "Could not validate credentials.") -> None:
        super().__init__(detail)
        self.detail = detail


def parse_bearer_token(authorization_header: str | None) -> str:
    """Extract a non-empty bearer token from an Authorization header value.

    Accepts strictly ``Bearer <single-non-whitespace-token>`` per RFC 6750.
    """
    if not authorization_header:
        raise MCPBearerAuthError()

    parts = authorization_header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise MCPBearerAuthError()

    return parts[1]


def verify_mcp_bearer_token(
    authorization_header: str | None,
    *,
    settings: Settings,
) -> uuid.UUID:
    """Parse and cryptographically verify the bearer JWT without touching the DB.

    Validating the header and token signature before acquiring a database session
    prevents unauthenticated requests from consuming connection-pool resources.
    """
    token = parse_bearer_token(authorization_header)
    try:
        return decode_access_token(token, settings=settings)
    except InvalidTokenError as exc:
        raise MCPBearerAuthError() from exc


def resolve_active_mcp_user(
    user_id: uuid.UUID,
    *,
    session: object,
) -> AuthenticatedMCPUser:
    """Reload the verified user ID from the database and require an active account."""
    user = UserRepository(session).get_by_id(user_id)  # type: ignore[arg-type]
    if user is None or not user.is_active:
        raise MCPBearerAuthError()

    return AuthenticatedMCPUser(
        user_id=user.id,
        email=user.email,
        name=user.name,
    )


def authenticate_mcp_bearer_header(
    authorization_header: str | None,
    *,
    session: object,
    settings: Settings,
) -> AuthenticatedMCPUser:
    """Verify the bearer token and reload the active user from the database.

    Raises:
        MCPBearerAuthError: Missing, malformed, invalid, expired, or inactive user.
        AuthConfigurationError: Server JWT secret configuration is invalid.
    """
    user_id = verify_mcp_bearer_token(authorization_header, settings=settings)
    return resolve_active_mcp_user(user_id, session=session)


def build_unauthorized_response(detail: str = "Could not validate credentials.") -> JSONResponse:
    """Return an RFC 6750 HTTP 401 response without leaking token details."""
    return JSONResponse(
        status_code=401,
        content={"detail": detail},
        headers={"WWW-Authenticate": WWW_AUTHENTICATE_BEARER},
    )


def build_auth_config_error_response() -> JSONResponse:
    """Return a safe HTTP 500 response without exposing secret or config details."""
    return JSONResponse(
        status_code=500,
        content={"detail": "Authentication service is misconfigured."},
    )


def build_db_config_error_response() -> JSONResponse:
    """Return a safe HTTP 500 response without exposing database configuration details."""
    return JSONResponse(
        status_code=500,
        content={"detail": "Database service is misconfigured."},
    )
