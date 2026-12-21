"""Authentication, Argon2id hashing, JWT verification, and /api/auth/* integration tests."""

from __future__ import annotations

import base64
import json
import threading
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.core.security import (
    AuthConfigurationError,
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.models import UserModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "test-only-jwt-secret-key-at-least-32-chars!"
_WRONG_SECRET = "completely-different-secret-key-at-least-32!"
_VALID_PASSWORD = "Correct-Horse-Battery-Staple-42"


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "test",
        "jwt_secret_key": SecretStr(_TEST_SECRET),
        "jwt_algorithm": "HS256",
        "jwt_issuer": "twiggy-genie-api-test",
        "jwt_audience": "twiggy-genie-client-test",
        "jwt_access_token_expire_minutes": 15,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def auth_env(tmp_path: Path):
    """Isolated migrated SQLite DB, FastAPI app, session factory, and TestClient."""
    db_url = f"sqlite:///{(tmp_path / 'auth_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)

    @event.listens_for(engine, "connect")
    def _set_busy_timeout(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    factory = create_session_factory(engine)
    settings = _make_settings()
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_db
    try:
        with TestClient(app) as client:
            yield client, factory, settings
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# --- Password hashing tests ---


def test_argon2id_hashing_and_verification() -> None:
    hashed = hash_password(_VALID_PASSWORD)
    assert hashed != _VALID_PASSWORD
    assert hashed.startswith("$argon2id$")
    assert verify_password(_VALID_PASSWORD, hashed) is True
    assert verify_password("wrong-password-1234", hashed) is False
    assert verify_password(_VALID_PASSWORD, "not-a-valid-hash") is False
    assert verify_password("", hashed) is False
    # Distinct salts produce distinct hashes for the same password.
    assert hash_password(_VALID_PASSWORD) != hashed


def test_hash_password_rejects_blank() -> None:
    with pytest.raises(ValueError, match="whitespace"):
        hash_password("    ")


# --- Configuration & JWT unit tests ---


def test_production_requires_strong_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(app_env="production", jwt_secret_key=None)
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(app_env="staging", jwt_secret_key=None)
    with pytest.raises(ValidationError, match="32 characters"):
        Settings(app_env="development", jwt_secret_key=SecretStr("too-short-secret"))
    with pytest.raises(ValidationError, match="32 characters"):
        Settings(app_env="development", jwt_secret_key=SecretStr(" " * 40))


def test_jwt_valid_roundtrip_and_claims() -> None:
    settings = _make_settings()
    uid = uuid.uuid4()
    now = datetime.now(UTC)
    token, expires_in = create_access_token(user_id=uid, settings=settings, now=now)

    assert expires_in == 900
    assert decode_access_token(token, settings=settings) == uid

    claims = jwt.decode(
        token,
        _TEST_SECRET,
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    assert claims["sub"] == str(uid)
    assert claims["iss"] == settings.jwt_issuer
    assert claims["aud"] == settings.jwt_audience
    assert claims["exp"] - claims["iat"] == 900
    assert "jti" in claims


def test_jwt_rejects_expired_tampered_wrong_sig_and_wrong_alg() -> None:
    settings = _make_settings()
    uid = uuid.uuid4()
    now = datetime.now(UTC)

    expired_token, _ = create_access_token(
        user_id=uid,
        settings=settings,
        now=now - timedelta(minutes=20),
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(expired_token, settings=settings)

    valid_token, _ = create_access_token(user_id=uid, settings=settings, now=now)

    # Wrong signing secret.
    wrong_sig_settings = _make_settings(jwt_secret_key=SecretStr(_WRONG_SECRET))
    with pytest.raises(InvalidTokenError):
        decode_access_token(valid_token, settings=wrong_sig_settings)

    # Tampered payload bytes.
    header_b64, payload_b64, sig_b64 = valid_token.split(".")
    decoded_payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=="))
    decoded_payload["sub"] = str(uuid.uuid4())
    tampered_payload_b64 = (
        base64.urlsafe_b64encode(json.dumps(decoded_payload).encode()).rstrip(b"=").decode()
    )
    tampered = f"{header_b64}.{tampered_payload_b64}.{sig_b64}"
    with pytest.raises(InvalidTokenError):
        decode_access_token(tampered, settings=settings)

    # Unsigned `alg: none` token rejected.
    none_header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    none_token = f"{none_header}.{payload_b64}."
    with pytest.raises(InvalidTokenError):
        decode_access_token(none_token, settings=settings)

    # Wrong HMAC algorithm (HS512 instead of configured HS256).
    hs512_key = "hs512-wrong-algorithm-test-key-" + "x" * 40
    hs512_token = jwt.encode(
        decoded_payload,
        hs512_key,
        algorithm="HS512",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(hs512_token, settings=settings)


@pytest.mark.parametrize("missing_claim", ["sub", "iat", "exp", "iss", "aud"])
def test_jwt_rejects_missing_required_claim(missing_claim: str) -> None:
    settings = _make_settings()
    now_ts = int(datetime.now(UTC).timestamp())
    claims: dict[str, object] = {
        "sub": str(uuid.uuid4()),
        "iat": now_ts,
        "exp": now_ts + 900,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    del claims[missing_claim]
    token = jwt.encode(claims, _TEST_SECRET, algorithm="HS256")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings=settings)


def test_jwt_rejects_wrong_issuer_audience_and_non_uuid_sub() -> None:
    settings = _make_settings()
    now_ts = int(datetime.now(UTC).timestamp())

    base = {
        "sub": str(uuid.uuid4()),
        "iat": now_ts,
        "exp": now_ts + 900,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    for overrides in (
        {"iss": "other-issuer"},
        {"aud": "other-audience"},
        {"sub": "not-a-uuid"},
    ):
        bad = jwt.encode({**base, **overrides}, _TEST_SECRET, algorithm="HS256")
        with pytest.raises(InvalidTokenError):
            decode_access_token(bad, settings=settings)


def test_missing_secret_raises_auth_configuration_error() -> None:
    no_secret = Settings(app_env="development", jwt_secret_key=None)
    with pytest.raises(AuthConfigurationError):
        create_access_token(user_id=uuid.uuid4(), settings=no_secret)
    with pytest.raises(AuthConfigurationError):
        decode_access_token("a.b.c", settings=no_secret)


# --- Registration endpoint tests ---


def test_register_normalizes_email_hashes_password_and_hides_hash(auth_env) -> None:
    client, factory, _ = auth_env
    resp = client.post(
        "/api/auth/register",
        json={
            "name": "Asha Rao",
            "email": "  Asha.Rao@Example.COM  ",
            "password": _VALID_PASSWORD,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["access_token"]
    assert body["user"]["email"] == "asha.rao@example.com"
    assert body["user"]["name"] == "Asha Rao"
    assert body["user"]["is_active"] is True
    assert "password" not in body["user"]
    assert "password_hash" not in body["user"]
    assert _VALID_PASSWORD not in resp.text

    with factory() as session:
        user = session.scalar(select(UserModel).where(UserModel.email == "asha.rao@example.com"))
        assert user is not None
        assert user.password_hash != _VALID_PASSWORD
        assert user.password_hash.startswith("$argon2id$")
        assert verify_password(_VALID_PASSWORD, user.password_hash) is True


@pytest.mark.parametrize(
    "payload,leaked_secret",
    [
        ({"name": "Asha", "email": "not-an-email", "password": _VALID_PASSWORD}, _VALID_PASSWORD),
        ({"name": "Asha", "email": "a@example.com", "password": "weak-pw-99"}, "weak-pw-99"),
        ({"name": "Asha", "email": "a@example.com", "password": " " * 14}, None),
        ({"name": "   ", "email": "a@example.com", "password": _VALID_PASSWORD}, _VALID_PASSWORD),
        (
            {
                "name": "Asha",
                "email": "a@example.com",
                "password": _VALID_PASSWORD,
                "is_active": False,
            },
            _VALID_PASSWORD,
        ),
        (
            {
                "name": "Asha",
                "email": "a@example.com",
                "password": _VALID_PASSWORD,
                "role": "admin",
            },
            _VALID_PASSWORD,
        ),
        (
            {
                "name": "Asha",
                "email": "a@example.com",
                "password": _VALID_PASSWORD,
                "id": str(uuid.uuid4()),
            },
            _VALID_PASSWORD,
        ),
    ],
)
def test_register_validation_rejects_bad_or_privileged_inputs(
    auth_env,
    payload: dict[str, object],
    leaked_secret: str | None,
) -> None:
    client, _, _ = auth_env
    resp = client.post("/api/auth/register", json=payload)
    assert resp.status_code == 422
    if leaked_secret:
        assert leaked_secret not in resp.text


def test_register_duplicate_normalized_email_returns_409(auth_env) -> None:
    client, _, _ = auth_env
    first = client.post(
        "/api/auth/register",
        json={"name": "Asha", "email": "dup@example.com", "password": _VALID_PASSWORD},
    )
    assert first.status_code == 201

    second = client.post(
        "/api/auth/register",
        json={"name": "Asha 2", "email": "  DUP@EXAMPLE.COM ", "password": _VALID_PASSWORD},
    )
    assert second.status_code == 409
    assert "already exists" in second.json()["detail"].lower()


def test_register_concurrent_duplicate_email_only_one_succeeds(auth_env) -> None:
    client, _, _ = auth_env
    barrier = threading.Barrier(2)
    statuses: list[int] = []
    lock = threading.Lock()

    def _register() -> None:
        barrier.wait(timeout=5)
        resp = client.post(
            "/api/auth/register",
            json={
                "name": "Race User",
                "email": "race.dup@example.com",
                "password": _VALID_PASSWORD,
            },
        )
        with lock:
            statuses.append(resp.status_code)

    t1 = threading.Thread(target=_register)
    t2 = threading.Thread(target=_register)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert sorted(statuses) == [201, 409]


# --- Login & protected /api/auth/me tests ---


def test_login_generic_errors_and_case_insensitive_email(auth_env) -> None:
    client, factory, _ = auth_env
    reg = client.post(
        "/api/auth/register",
        json={"name": "Dev", "email": "dev@example.com", "password": _VALID_PASSWORD},
    )
    assert reg.status_code == 201

    ok = client.post(
        "/api/auth/login",
        json={"email": "  DEV@Example.COM ", "password": _VALID_PASSWORD},
    )
    assert ok.status_code == 200
    assert ok.json()["token_type"] == "bearer"
    assert "password_hash" not in ok.json()["user"]

    wrong_pw = client.post(
        "/api/auth/login",
        json={"email": "dev@example.com", "password": "wrong-password-1234"},
    )
    unknown = client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": _VALID_PASSWORD},
    )
    assert wrong_pw.status_code == 401
    assert unknown.status_code == 401
    assert wrong_pw.json()["detail"] == unknown.json()["detail"] == "Invalid email or password."
    assert wrong_pw.headers.get("www-authenticate") == "Bearer"

    # Inactive account cannot log in and returns the same generic 401 message.
    with factory() as session:
        user = session.scalar(select(UserModel).where(UserModel.email == "dev@example.com"))
        assert user is not None
        user.is_active = False
        session.commit()

    inactive = client.post(
        "/api/auth/login",
        json={"email": "dev@example.com", "password": _VALID_PASSWORD},
    )
    assert inactive.status_code == 401
    assert inactive.json()["detail"] == "Invalid email or password."


def test_me_requires_valid_token_and_ignores_spoofed_identity(auth_env) -> None:
    client, factory, settings = auth_env
    reg = client.post(
        "/api/auth/register",
        json={"name": "Meera", "email": "meera@example.com", "password": _VALID_PASSWORD},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    # Valid token works and ignores spoofed query param / custom header.
    other_id = str(uuid.uuid4())
    me = client.get(
        f"/api/auth/me?user_id={other_id}",
        headers={"Authorization": f"Bearer {token}", "X-User-Id": other_id},
    )
    assert me.status_code == 200
    assert me.json()["id"] == user_id
    assert me.json()["email"] == "meera@example.com"
    assert "password_hash" not in me.json()

    # Missing, malformed, non-bearer, invalid, and expired tokens all return 401.
    for headers in (
        {},
        {"Authorization": "Basic abcdef"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer not.a.jwt"},
    ):
        resp = client.get("/api/auth/me", headers=headers)
        assert resp.status_code == 401
        assert resp.headers.get("www-authenticate") == "Bearer"

    expired, _ = create_access_token(
        user_id=uuid.UUID(user_id),
        settings=settings,
        now=datetime.now(UTC) - timedelta(minutes=30),
    )
    exp_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert exp_resp.status_code == 401

    # Deactivating the user invalidates even a previously issued valid token.
    with factory() as session:
        user = session.get(UserModel, uuid.UUID(user_id))
        assert user is not None
        user.is_active = False
        session.commit()

    deactivated = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert deactivated.status_code == 401


def test_health_endpoint_remains_unauthenticated_and_ok(auth_env) -> None:
    client, _, _ = auth_env
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "twiggy-genie-api"}
