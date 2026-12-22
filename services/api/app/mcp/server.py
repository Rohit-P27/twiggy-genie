"""MCP server construction and authenticated Streamable HTTP ASGI integration."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

from app.core.config import Settings
from app.core.security import AuthConfigurationError
from app.db.session import DatabaseConfigurationError, get_db_session, get_session_factory
from app.mcp.auth import (
    MCPBearerAuthError,
    build_auth_config_error_response,
    build_db_config_error_response,
    build_unauthorized_response,
    resolve_active_mcp_user,
    verify_mcp_bearer_token,
)
from app.mcp.context import MCP_USER_STATE_KEY, authenticated_mcp_user
from app.mcp.registry import register_tools

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "Twiggy Genie"
MCP_SERVER_INSTRUCTIONS = (
    "Authenticated MCP server for Twiggy Genie food ordering. "
    "No commerce tools are registered in this foundation phase."
)

SessionOverridesProvider = Callable[[], dict[Any, Callable[..., Any]]]


def create_mcp_server(settings: Settings) -> FastMCP:
    """Construct the official FastMCP server configured for Streamable HTTP.

    Uses ``stateless_http=True`` by default so every request carries its own
    verified JWT bearer identity with no shared mutable session state across
    users or workers.
    """
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.mcp_allowed_hosts_list,
        allowed_origins=settings.mcp_allowed_origins_list,
    )
    mcp_server = FastMCP(
        name=MCP_SERVER_NAME,
        instructions=MCP_SERVER_INSTRUCTIONS,
        streamable_http_path=settings.mcp_path,
        stateless_http=settings.mcp_stateless_http,
        json_response=settings.mcp_json_response,
        transport_security=transport_security,
    )
    register_tools(mcp_server)
    return mcp_server


@contextmanager
def _open_request_session(
    settings: Settings,
    dependency_overrides_provider: SessionOverridesProvider | None,
) -> Iterator[Session]:
    """Open a DB session reusing FastAPI's ``get_db_session`` override when present."""
    overrides = dependency_overrides_provider() if dependency_overrides_provider else {}
    override = overrides.get(get_db_session)
    if override is not None:
        generator = override()
        try:
            session = next(generator)
        except StopIteration as exc:
            raise RuntimeError("Database session dependency override yielded no session.") from exc
        try:
            yield session
        except BaseException as exc:
            with suppress(StopIteration):
                generator.throw(exc)
            raise
        else:
            with suppress(StopIteration):
                next(generator)
        return

    session = get_session_factory(settings)()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _extract_authorization_header(scope: Scope) -> str | None:
    """Extract the single Authorization header value from an ASGI scope."""
    headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
    matches = [value for key, value in headers if key.lower() == b"authorization"]
    if len(matches) != 1:
        return None
    try:
        return matches[0].decode("latin-1")
    except UnicodeDecodeError:
        return None


class MCPAuthASGIApp:
    """ASGI wrapper enforcing per-request JWT bearer auth before MCP transport handling.

    ``StreamableHTTPSessionManager.run()`` may only be called once per instance.
    Calling :meth:`run` inside the FastAPI lifespan creates a fresh ``FastMCP``
    server and session manager for each subsequent lifespan cycle (for example,
    repeated ``TestClient(app)`` contexts in tests) using only public SDK APIs.
    """

    def __init__(
        self,
        mcp_server: FastMCP,
        settings: Settings,
        *,
        dependency_overrides_provider: SessionOverridesProvider | None = None,
    ) -> None:
        self._mcp_server = mcp_server
        self._settings = settings
        self._dependency_overrides_provider = dependency_overrides_provider
        self._active_session_manager: StreamableHTTPSessionManager | None = None
        self._has_started_once = False

    @property
    def mcp_server(self) -> FastMCP:
        """Expose the active (or most recently configured) FastMCP instance."""
        return self._mcp_server

    @asynccontextmanager
    async def run(self) -> AsyncIterator[FastMCP]:
        """Start a fresh MCP session manager for the duration of one app lifespan."""
        if self._active_session_manager is not None:
            raise RuntimeError("MCP session manager is already running for this app.")

        if self._has_started_once:
            # Recreate via the public factory so no exited session manager is reused.
            active_server = create_mcp_server(self._settings)
        else:
            # Reuse the initial instance on first startup so tools registered on
            # app.state.mcp_server before entering lifespan remain intact.
            active_server = self._mcp_server
            self._has_started_once = True

        # Trigger lazy creation of StreamableHTTPSessionManager via public SDK API.
        active_server.streamable_http_app()
        session_manager = active_server.session_manager

        self._mcp_server = active_server
        self._active_session_manager = session_manager
        try:
            async with session_manager.run():
                yield active_server
        finally:
            self._active_session_manager = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return

        auth_header = _extract_authorization_header(scope)
        try:
            # Verify the bearer header and JWT signature before acquiring a DB
            # session so unauthenticated traffic cannot exhaust the pool.
            user_id = verify_mcp_bearer_token(auth_header, settings=self._settings)
            with _open_request_session(
                self._settings,
                self._dependency_overrides_provider,
            ) as session:
                user = resolve_active_mcp_user(user_id, session=session)
        except MCPBearerAuthError as exc:
            logger.debug("Rejected unauthenticated MCP request.")
            response = build_unauthorized_response(exc.detail)
            await response(scope, receive, send)
            return
        except AuthConfigurationError:
            logger.error("MCP request rejected due to invalid JWT configuration.")
            response = build_auth_config_error_response()
            await response(scope, receive, send)
            return
        except DatabaseConfigurationError:
            logger.error("MCP request rejected due to missing DATABASE_URL configuration.")
            response = build_db_config_error_response()
            await response(scope, receive, send)
            return

        session_manager = self._active_session_manager
        if session_manager is None:
            raise RuntimeError("MCP session manager is not running.")

        # Copy scope state so concurrent requests never share mutable state dictionaries.
        state = dict(scope.get("state") or {})
        state[MCP_USER_STATE_KEY] = user
        authenticated_scope = {**scope, "state": state}

        with authenticated_mcp_user(user):
            await session_manager.handle_request(
                authenticated_scope,
                receive,
                send,
            )
