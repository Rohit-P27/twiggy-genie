"""Argon2id password hashing and HS256 JWT access-token utilities."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from functools import lru_cache

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

# Explicit Argon2id parameters aligned with OWASP recommendations.
_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

_REQUIRED_JWT_CLAIMS = ["sub", "iat", "exp", "iss", "aud"]


class AuthConfigurationError(RuntimeError):
    """Raised when JWT signing or verification is attempted without a valid secret."""


class InvalidTokenError(ValueError):
    """Raised when a bearer token is malformed, expired, tampered, or otherwise invalid."""


def require_jwt_secret(settings: Settings) -> str:
    """Return the configured JWT signing secret or fail safely."""
    if settings.jwt_secret_key is None:
        raise AuthConfigurationError(
            "JWT_SECRET_KEY is not configured. Set a strong secret (>= 32 chars) in environment."
        )
    secret = settings.jwt_secret_key.get_secret_value()
    if not secret.strip() or len(secret) < 32:
        raise AuthConfigurationError("JWT_SECRET_KEY must be at least 32 non-blank characters.")
    return secret


def hash_password(plain_password: str) -> str:
    """Hash a non-blank plaintext password with Argon2id."""
    if not plain_password.strip():
        raise ValueError("Password must not be empty or whitespace-only.")
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id PHC hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


@lru_cache(maxsize=1)
def get_dummy_password_hash() -> str:
    """Lazily compute a single Argon2id hash used to equalize unknown-email login timing."""
    return _PASSWORD_HASHER.hash(f"timing-equalizer-{uuid.uuid4()}")


def create_access_token(
    *,
    user_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[str, int]:
    """Sign a short-lived JWT access token containing the user's database UUID as `sub`."""
    secret = require_jwt_secret(settings)
    issued_at = now or datetime.now(UTC)
    if issued_at.tzinfo is None or issued_at.utcoffset() is None:
        raise ValueError("Token timestamp must be timezone-aware.")

    expires_in = settings.jwt_access_token_expire_minutes * 60
    iat_ts = int(issued_at.timestamp())
    exp_ts = iat_ts + expires_in
    payload = {
        "sub": str(user_id),
        "iat": iat_ts,
        "exp": exp_ts,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "jti": str(uuid.uuid4()),
    }
    token = jwt.encode(payload, secret, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str, *, settings: Settings) -> uuid.UUID:
    """Verify a JWT access token and return the authenticated user's UUID subject."""
    if not token or not token.strip():
        raise InvalidTokenError("Invalid or expired authentication token.")

    secret = require_jwt_secret(settings)
    try:
        # Never trust the token header's `alg`; pin strictly to configured algorithm.
        payload = jwt.decode(
            token,
            secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={
                "require": _REQUIRED_JWT_CLAIMS,
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError("Invalid or expired authentication token.") from exc

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str) or not raw_sub:
        raise InvalidTokenError("Invalid or expired authentication token.")

    try:
        return uuid.UUID(raw_sub)
    except ValueError as exc:
        raise InvalidTokenError("Invalid or expired authentication token.") from exc
