"""Authentication HTTP routes: register, login, and current-user lookup."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_app_settings, get_current_user
from app.core.config import Settings
from app.core.security import AuthConfigurationError
from app.db.models import UserModel
from app.db.session import get_db_session
from app.schemas.auth import (
    AuthLoginRequest,
    AuthRegisterRequest,
    AuthUserResponse,
    TokenResponse,
)
from app.services.auth_service import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    authenticate_user,
    register_user,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(
    payload: AuthRegisterRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> TokenResponse:
    """Create a user with an Argon2id password hash and return a bearer token."""
    try:
        user, access_token, expires_in = register_user(
            session,
            payload=payload,
            settings=settings,
        )
    except EmailAlreadyRegisteredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service is misconfigured.",
        ) from exc

    return TokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=AuthUserResponse.from_orm_user(user),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password",
)
def login(
    payload: AuthLoginRequest,
    session: Session = Depends(get_db_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> TokenResponse:
    """Verify credentials and issue a signed short-lived bearer access token."""
    try:
        user, access_token, expires_in = authenticate_user(
            session,
            payload=payload,
            settings=settings,
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service is misconfigured.",
        ) from exc

    return TokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=AuthUserResponse.from_orm_user(user),
    )


@router.get(
    "/me",
    response_model=AuthUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the currently authenticated user",
)
def get_me(
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
) -> AuthUserResponse:
    """Return safe public account details for the bearer-authenticated user."""
    return AuthUserResponse.from_orm_user(current_user)
