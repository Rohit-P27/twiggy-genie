"""Database-backed user registration and authentication service."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    get_dummy_password_hash,
    hash_password,
    require_jwt_secret,
    verify_password,
)
from app.db.models import UserModel
from app.repositories import UserRepository
from app.schemas.auth import AuthLoginRequest, AuthRegisterRequest


class EmailAlreadyRegisteredError(ValueError):
    """Raised when registering an email that already exists (case-insensitive)."""


class InvalidCredentialsError(ValueError):
    """Raised for unknown email, wrong password, or inactive account on login."""


def register_user(
    session: Session,
    *,
    payload: AuthRegisterRequest,
    settings: Settings,
) -> tuple[UserModel, str, int]:
    """Register a new active user with an Argon2id password hash and issue a JWT.

    Relies on the database unique index `ix_users_email` so concurrent duplicate
    registrations are rejected atomically with `EmailAlreadyRegisteredError`.
    """
    # Fail fast before inserting a user if JWT signing is not configured.
    require_jwt_secret(settings)

    password_hash = hash_password(payload.password.get_secret_value())
    repo = UserRepository(session)

    try:
        user = repo.create(
            name=payload.name,
            email=payload.email,
            password_hash=password_hash,
            is_active=True,
        )
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise EmailAlreadyRegisteredError("An account with this email already exists.") from exc

    session.refresh(user)
    access_token, expires_in = create_access_token(user_id=user.id, settings=settings)
    return user, access_token, expires_in


def authenticate_user(
    session: Session,
    *,
    payload: AuthLoginRequest,
    settings: Settings,
) -> tuple[UserModel, str, int]:
    """Authenticate a user by normalized email and password and issue a JWT.

    Returns the same generic `InvalidCredentialsError` for unknown emails,
    wrong passwords, and inactive accounts to prevent user enumeration.
    """
    require_jwt_secret(settings)

    raw_password = payload.password.get_secret_value()
    user = UserRepository(session).get_by_email(payload.email)
    if user is None:
        # Equalize response timing against wrong-password attempts.
        verify_password(raw_password, get_dummy_password_hash())
        raise InvalidCredentialsError("Invalid email or password.")

    if not verify_password(raw_password, user.password_hash):
        raise InvalidCredentialsError("Invalid email or password.")

    if not user.is_active:
        raise InvalidCredentialsError("Invalid email or password.")

    access_token, expires_in = create_access_token(user_id=user.id, settings=settings)
    return user, access_token, expires_in
