"""Phase 12 MCP foundation tests: Streamable HTTP transport, auth, and isolation."""

from __future__ import annotations

import logging
import socket
import threading
import time
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import httpx
import jwt
import pytest
import uvicorn
from alembic.config import Config
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr, ValidationError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.models import UserModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app
from app.mcp import (
    AuthenticatedMCPUser,
    MCPAuthenticationError,
    get_authenticated_mcp_user,
    parse_bearer_token,
)
from app.mcp.auth import MCPBearerAuthError
from app.repositories import UserRepository

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "mcp-test-only-jwt-secret-key-at-least-32-chars!"
_WRONG_SECRET = "wrong-mcp-jwt-secret-key-at-least-32-characters!"
_VALID_PASSWORD = "Correct-Horse-Battery-Staple-42"
_MCP_ACCEPT = "application/json, text/event-stream"


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "test",
        "jwt_secret_key": SecretStr(_TEST_SECRET),
        "jwt_algorithm": "HS256",
        "jwt_issuer": "twiggy-genie-api-test",
        "jwt_audience": "twiggy-genie-client-test",
        "jwt_access_token_expire_minutes": 15,
        "mcp_enabled": True,
        "mcp_path": "/mcp",
        "mcp_stateless_http": True,
        "mcp_json_response": True,
        "mcp_allowed_hosts": "127.0.0.1:*,localhost:*,testserver",
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _init_request_payload(request_id: int = 1) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
        },
    }


def _create_user(
    factory: Any,
    *,
    name: str,
    email: str,
    is_active: bool = True,
) -> UserModel:
    session: Session = factory()
    try:
        user = UserRepository(session).create(
            name=name,
            email=email,
            password_hash=hash_password(_VALID_PASSWORD),
            is_active=is_active,
        )
        session.commit()
        session.refresh(user)
        return user
    finally:
        session.close()


def _attach_db_override(app: Any, factory: Any) -> None:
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


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(url, timeout=0.5, trust_env=False)
            if resp.status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for local test server at {url}")


@pytest.fixture()
def mcp_env(tmp_path: Path):
    """Isolated migrated SQLite database, settings, FastAPI app, and seeded users."""
    db_url = f"sqlite:///{(tmp_path / 'mcp_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    settings = _make_settings()
    app = create_app(settings)
    _attach_db_override(app, factory)

    alice = _create_user(factory, name="Alice Rao", email="alice@example.com")
    bob = _create_user(factory, name="Bob Nair", email="bob@example.com")
    inactive = _create_user(
        factory,
        name="Inactive User",
        email="inactive@example.com",
        is_active=False,
    )

    alice_token, _ = create_access_token(user_id=alice.id, settings=settings)
    bob_token, _ = create_access_token(user_id=bob.id, settings=settings)
    inactive_token, _ = create_access_token(user_id=inactive.id, settings=settings)

    try:
        yield {
            "app": app,
            "factory": factory,
            "settings": settings,
            "alice": alice,
            "bob": bob,
            "inactive": inactive,
            "alice_token": alice_token,
            "bob_token": bob_token,
            "inactive_token": inactive_token,
        }
    finally:
        engine.dispose()


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": _MCP_ACCEPT,
        "Content-Type": "application/json",
    }


def _make_custom_jwt(
    *,
    secret: str = _TEST_SECRET,
    sub: str | None = None,
    iss: str = "twiggy-genie-api-test",
    aud: str = "twiggy-genie-client-test",
    exp_delta: timedelta = timedelta(minutes=15),
    include_sub: bool = True,
) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "iat": int(now.timestamp()),
        "exp": int((now + exp_delta).timestamp()),
        "iss": iss,
        "aud": aud,
    }
    if include_sub:
        payload["sub"] = sub if sub is not None else str(uuid.uuid4())
    return jwt.encode(payload, secret, algorithm="HS256")


# ---------------------------------------------------------------------------
# Protocol handshake & empty tool surface
# ---------------------------------------------------------------------------


def test_initialize_notification_and_discovery_tools_list(mcp_env: dict[str, Any]) -> None:
    app = mcp_env["app"]
    headers = _auth_headers(mcp_env["alice_token"])

    with TestClient(app) as client:
        init_resp = client.post("/mcp", headers=headers, json=_init_request_payload(1))
        assert init_resp.status_code == 200
        init_body = init_resp.json()
        assert init_body["jsonrpc"] == "2.0"
        assert init_body["id"] == 1
        result = init_body["result"]
        assert result["serverInfo"]["name"] == "Twiggy Genie"
        assert result["protocolVersion"]
        assert "tools" in result["capabilities"]

        notif_resp = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif_resp.status_code == 202

        tools_resp = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert tools_resp.status_code == 200
        tool_names = sorted(t["name"] for t in tools_resp.json()["result"]["tools"])
        assert tool_names == [
            "add_to_cart",
            "clear_cart",
            "get_menu",
            "remove_cart_item",
            "search_restaurants",
            "update_cart_item",
            "view_cart",
        ]


def test_official_mcp_client_connects_and_lists_discovery_tools(mcp_env: dict[str, Any]) -> None:
    app = mcp_env["app"]
    token = mcp_env["alice_token"]
    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        _wait_for_server(f"http://127.0.0.1:{port}/health")

        async def _run_client() -> tuple[str, str, list[Any]]:
            http_client = httpx.AsyncClient(
                headers={"Authorization": f"Bearer {token}"},
                trust_env=False,
                timeout=10.0,
            )
            async with (
                http_client,
                streamable_http_client(
                    f"http://127.0.0.1:{port}/mcp",
                    http_client=http_client,
                ) as (read_stream, write_stream, _get_session_id),
                ClientSession(read_stream, write_stream) as session,
            ):
                init = await session.initialize()
                tools_result = await session.list_tools()
                return init.serverInfo.name, init.protocolVersion, list(tools_result.tools)

        server_name, protocol_version, tools = anyio.run(_run_client)
        assert server_name == "Twiggy Genie"
        assert protocol_version
        assert sorted(t.name for t in tools) == [
            "add_to_cart",
            "clear_cart",
            "get_menu",
            "remove_cart_item",
            "search_restaurants",
            "update_cart_item",
            "view_cart",
        ]
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


def test_malformed_json_invalid_rpc_and_unknown_method(mcp_env: dict[str, Any]) -> None:
    app = mcp_env["app"]
    headers = _auth_headers(mcp_env["alice_token"])

    with TestClient(app) as client:
        bad_json = client.post("/mcp", headers=headers, content=b"{not-valid-json")
        assert bad_json.status_code == 400
        assert bad_json.json()["error"]["code"] == -32700

        invalid_rpc = client.post("/mcp", headers=headers, json={"foo": "bar"})
        assert invalid_rpc.status_code == 400
        assert invalid_rpc.json()["error"]["code"] == -32602

        unknown_method = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 9, "method": "twiggy/does_not_exist"},
        )
        assert unknown_method.status_code == 200
        assert "error" in unknown_method.json()


# ---------------------------------------------------------------------------
# Authentication & security tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_header",
    [
        None,
        "",
        "   ",
        "Basic dXNlcjpwYXNz",
        "Bearer",
        "Bearer   ",
        "Bearer part1 part2",
    ],
)
def test_parse_bearer_token_rejects_malformed_headers(raw_header: str | None) -> None:
    with pytest.raises(MCPBearerAuthError):
        parse_bearer_token(raw_header)


def test_unauthenticated_and_invalid_tokens_rejected_with_401(
    mcp_env: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = mcp_env["app"]
    alice: UserModel = mcp_env["alice"]
    settings: Settings = mcp_env["settings"]

    expired = _make_custom_jwt(sub=str(alice.id), exp_delta=timedelta(seconds=-60))
    wrong_iss = _make_custom_jwt(sub=str(alice.id), iss="other-issuer")
    wrong_aud = _make_custom_jwt(sub=str(alice.id), aud="other-audience")
    wrong_sig = _make_custom_jwt(secret=_WRONG_SECRET, sub=str(alice.id))
    non_uuid_sub = _make_custom_jwt(sub="not-a-uuid")
    missing_sub = _make_custom_jwt(include_sub=False)
    deleted_user_token, _ = create_access_token(user_id=uuid.uuid4(), settings=settings)

    bad_headers = [
        {"Accept": _MCP_ACCEPT},  # missing Authorization
        {"Authorization": "Basic dXNlcjpwYXNz", "Accept": _MCP_ACCEPT},
        {"Authorization": "Bearer", "Accept": _MCP_ACCEPT},
        {"Authorization": "Bearer not-a-real-jwt", "Accept": _MCP_ACCEPT},
        _auth_headers(expired),
        _auth_headers(wrong_iss),
        _auth_headers(wrong_aud),
        _auth_headers(wrong_sig),
        _auth_headers(non_uuid_sub),
        _auth_headers(missing_sub),
        _auth_headers(mcp_env["inactive_token"]),
        _auth_headers(deleted_user_token),
    ]

    with caplog.at_level(logging.DEBUG), TestClient(app) as client:
        for hdrs in bad_headers:
            resp = client.post("/mcp", headers=hdrs, json=_init_request_payload(1))
            assert resp.status_code == 401
            assert resp.headers.get("WWW-Authenticate") == "Bearer"
            assert resp.json() == {"detail": "Could not validate credentials."}

    # Ensure raw bearer tokens are never written to logs.
    for token in (expired, wrong_iss, wrong_aud, wrong_sig, mcp_env["inactive_token"]):
        assert token not in caplog.text


def test_duplicate_authorization_headers_rejected(mcp_env: dict[str, Any]) -> None:
    app = mcp_env["app"]
    token = mcp_env["alice_token"]

    async def _send_duplicate() -> httpx.Response:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            return await client.post(
                "/mcp",
                headers=[
                    ("Authorization", f"Bearer {token}"),
                    ("Authorization", f"Bearer {token}"),
                    ("Accept", _MCP_ACCEPT),
                    ("Content-Type", "application/json"),
                ],
                json=_init_request_payload(1),
            )

    resp = anyio.run(_send_duplicate)
    assert resp.status_code == 401
    assert resp.headers.get("WWW-Authenticate") == "Bearer"


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE", "HEAD"])
@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_no_auth_bypass_across_methods_and_trailing_slash(
    mcp_env: dict[str, Any],
    method: str,
    path: str,
) -> None:
    app = mcp_env["app"]
    with TestClient(app) as client:
        resp = client.request(method, path, follow_redirects=False)
        assert resp.status_code == 401
        assert resp.headers.get("WWW-Authenticate") == "Bearer"


def test_missing_jwt_secret_fails_safely_with_500(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'nosecret.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    settings = Settings(app_env="test", jwt_secret_key=None)
    app = create_app(settings)
    _attach_db_override(app, factory)

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/mcp",
                headers=_auth_headers("any.jwt.token"),
                json=_init_request_payload(1),
            )
            assert resp.status_code == 500
            assert resp.json() == {"detail": "Authentication service is misconfigured."}
    finally:
        engine.dispose()


def test_dns_rebinding_rejects_disallowed_host_and_origin(mcp_env: dict[str, Any]) -> None:
    app = mcp_env["app"]
    token = mcp_env["alice_token"]

    with TestClient(app) as client:
        bad_host = client.post(
            "/mcp",
            headers={**_auth_headers(token), "Host": "evil.example"},
            json=_init_request_payload(1),
        )
        assert bad_host.status_code == 421

        bad_origin = client.post(
            "/mcp",
            headers={**_auth_headers(token), "Origin": "https://evil.example"},
            json=_init_request_payload(1),
        )
        assert bad_origin.status_code == 403


def test_valid_token_never_logged(
    mcp_env: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    app = mcp_env["app"]
    token = mcp_env["alice_token"]

    with caplog.at_level(logging.DEBUG), TestClient(app) as client:
        resp = client.post("/mcp", headers=_auth_headers(token), json=_init_request_payload(1))
        assert resp.status_code == 200

    assert token not in caplog.text


# ---------------------------------------------------------------------------
# User identity propagation & concurrency isolation
# ---------------------------------------------------------------------------


def test_get_authenticated_mcp_user_raises_without_context() -> None:
    with pytest.raises(MCPAuthenticationError):
        get_authenticated_mcp_user()


def test_concurrent_users_are_isolated_and_client_user_id_is_ignored(tmp_path: Path) -> None:
    """Register a test-only tool on an isolated app to prove task-safe user isolation."""
    db_url = f"sqlite:///{(tmp_path / 'isolation.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    settings = _make_settings()
    app = create_app(settings)
    _attach_db_override(app, factory)

    alice = _create_user(factory, name="Alice Rao", email="alice@example.com")
    bob = _create_user(factory, name="Bob Nair", email="bob@example.com")
    alice_token, _ = create_access_token(user_id=alice.id, settings=settings)
    bob_token, _ = create_access_token(user_id=bob.id, settings=settings)

    # Test-only tool on this isolated test app (never added to app/mcp/registry.py).
    @app.state.mcp_server.tool()
    async def _test_whoami(user_id: str | None = None) -> dict[str, str]:
        _ = user_id  # Intentionally ignored: identity comes strictly from verified JWT.
        await anyio.sleep(0.02)
        current: AuthenticatedMCPUser = get_authenticated_mcp_user()
        return {"user_id": str(current.user_id), "email": current.email, "name": current.name}

    async def _run_concurrent() -> list[tuple[str, dict[str, Any]]]:
        results: list[tuple[str, dict[str, Any]]] = []

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):

            async def _call(label: str, token: str, spoofed_id: uuid.UUID, idx: int) -> None:
                resp = await client.post(
                    "/mcp",
                    headers=_auth_headers(token),
                    json={
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "tools/call",
                        "params": {
                            "name": "_test_whoami",
                            "arguments": {"user_id": str(spoofed_id)},
                        },
                    },
                )
                assert resp.status_code == 200
                results.append((label, resp.json()))

            async with anyio.create_task_group() as tg:
                for i in range(4):
                    tg.start_soon(_call, "alice", alice_token, bob.id, i * 2 + 1)
                    tg.start_soon(_call, "bob", bob_token, alice.id, i * 2 + 2)

        return results

    try:
        outcomes = anyio.run(_run_concurrent)
        assert len(outcomes) == 8
        for label, body in outcomes:
            structured = body["result"]["structuredContent"]
            if label == "alice":
                assert structured["user_id"] == str(alice.id)
                assert structured["email"] == "alice@example.com"
            else:
                assert structured["user_id"] == str(bob.id)
                assert structured["email"] == "bob@example.com"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Configuration & regression checks
# ---------------------------------------------------------------------------


def test_mcp_settings_validation() -> None:
    with pytest.raises(ValidationError):
        _make_settings(app_env="production", mcp_allowed_hosts="*")
    with pytest.raises(ValidationError):
        _make_settings(mcp_allowed_hosts="   ")
    with pytest.raises(ValidationError):
        _make_settings(mcp_path="/mcp/")
    with pytest.raises(ValidationError):
        _make_settings(mcp_path="/mcp//sub")


def test_unauthenticated_request_does_not_acquire_db_session() -> None:
    app = create_app(_make_settings())
    db_calls = 0

    def _fail_if_called() -> Generator[Session, None, None]:
        nonlocal db_calls
        db_calls += 1
        raise AssertionError("DB session must not be opened for unauthenticated requests.")

    app.dependency_overrides[get_db_session] = _fail_if_called
    with TestClient(app) as client:
        resp = client.post("/mcp", json=_init_request_payload(1))
        assert resp.status_code == 401
        assert resp.headers.get("WWW-Authenticate") == "Bearer"
    assert db_calls == 0


def test_repeated_app_lifespan_recreates_mcp_session_manager(mcp_env: dict[str, Any]) -> None:
    """Entering and exiting TestClient(app) multiple times must use fresh session managers."""
    app = mcp_env["app"]
    headers = _auth_headers(mcp_env["alice_token"])
    seen_servers: list[Any] = []
    seen_managers: list[Any] = []

    for cycle in range(1, 4):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            # Keep strong references so CPython cannot reuse object ids across cycles.
            seen_servers.append(app.state.mcp_server)
            seen_managers.append(app.state.mcp_server.session_manager)

            unauth = client.post("/mcp", json=_init_request_payload(cycle))
            assert unauth.status_code == 401
            assert unauth.headers.get("WWW-Authenticate") == "Bearer"

            init_resp = client.post("/mcp", headers=headers, json=_init_request_payload(cycle))
            assert init_resp.status_code == 200
            assert init_resp.json()["result"]["serverInfo"]["name"] == "Twiggy Genie"

            tools_resp = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": cycle + 10, "method": "tools/list", "params": {}},
            )
            assert tools_resp.status_code == 200
            tool_names = sorted(t["name"] for t in tools_resp.json()["result"]["tools"])
            assert tool_names == [
                "add_to_cart",
                "clear_cart",
                "get_menu",
                "remove_cart_item",
                "search_restaurants",
                "update_cart_item",
                "view_cart",
            ]

    # Every lifespan cycle must receive a distinct FastMCP and session manager instance.
    assert len({id(server) for server in seen_servers}) == 3
    assert len({id(manager) for manager in seen_managers}) == 3


def test_health_unaffected_and_mcp_can_be_disabled() -> None:
    disabled_app = create_app(_make_settings(mcp_enabled=False))
    with TestClient(disabled_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "service": "twiggy-genie-api"}

        mcp_resp = client.post("/mcp", json=_init_request_payload(1))
        assert mcp_resp.status_code == 404
