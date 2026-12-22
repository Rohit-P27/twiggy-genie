"""Reusable FastAPI dependencies for settings and authenticated user resolution."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import AuthConfigurationError, InvalidTokenError, decode_access_token
from app.db.models import UserModel
from app.db.session import get_db_session
from app.repositories import UserRepository

# auto_error=False ensures missing or malformed headers consistently return HTTP 401
# with a WWW-Authenticate: Bearer challenge instead of framework-dependent 403 responses.
_bearer_scheme = HTTPBearer(auto_error=False)

_UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials.",
        headers=_UNAUTHORIZED_HEADERS,
    )


def get_app_settings(request: Request) -> Settings:
    """Return the Settings instance bound to the current FastAPI application."""
    return request.app.state.settings  # type: ignore[no-any-return]


def get_current_time() -> datetime:
    """Injectable UTC clock dependency for deterministic schedule evaluation in tests."""
    return datetime.now(UTC)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> UserModel:
    """Verify the bearer JWT and return the active authenticated database user.

    Identity is resolved strictly from the cryptographically verified `sub`
    claim and reloaded from the database; query parameters and request bodies
    are never consulted.
    """
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized()

    try:
        user_id = decode_access_token(credentials.credentials, settings=settings)
    except InvalidTokenError as exc:
        raise _unauthorized() from exc
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service is misconfigured.",
        ) from exc

    user = UserRepository(session).get_by_id(user_id)
    if user is None or not user.is_active:
        raise _unauthorized()

    return user
