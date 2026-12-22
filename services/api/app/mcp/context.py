"""Request-scoped authenticated user identity context for MCP handlers.

Identity is bound exclusively by the server-side ASGI bearer-auth layer after
cryptographically verifying the JWT and confirming the database account is
active. Future MCP tools (Phases 13–16) must read the caller via
``get_authenticated_mcp_user()`` and must never accept ``user_id`` as authority
from tool arguments or JSON-RPC metadata.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from mcp.server.lowlevel.server import request_ctx

# ASGI scope["state"] key populated by MCPAuthASGIApp before delegating to the
# MCP Streamable HTTP transport. Using scope state also survives the anyio
# task-group boundary in StreamableHTTPSessionManager._handle_stateless_request,
# where child server tasks inherit lifespan ContextVars rather than the caller's.
MCP_USER_STATE_KEY = "mcp_user"


@dataclass(frozen=True, slots=True)
class AuthenticatedMCPUser:
    """Immutable snapshot of the authenticated database user for one MCP request."""

    user_id: uuid.UUID
    email: str
    name: str


class MCPAuthenticationError(RuntimeError):
    """Raised when an MCP operation executes without a verified user identity."""


_current_mcp_user: ContextVar[AuthenticatedMCPUser | None] = ContextVar(
    "twiggy_mcp_current_user",
    default=None,
)


@contextmanager
def authenticated_mcp_user(user: AuthenticatedMCPUser) -> Iterator[AuthenticatedMCPUser]:
    """Bind an authenticated MCP user to the current task context and reset on exit."""
    token = _current_mcp_user.set(user)
    try:
        yield user
    finally:
        _current_mcp_user.reset(token)


def get_authenticated_mcp_user() -> AuthenticatedMCPUser:
    """Return the verified user bound to the active MCP request.

    Checks the task-local ContextVar first, then falls back to the Starlette
    request state attached by ``StreamableHTTPServerTransport`` for handlers
    running inside the session manager's task group.
    """
    user = _current_mcp_user.get()
    if user is not None:
        return user

    ctx = request_ctx.get(None)
    request = getattr(ctx, "request", None) if ctx is not None else None
    state = getattr(request, "state", None) if request is not None else None
    state_user = getattr(state, MCP_USER_STATE_KEY, None) if state is not None else None
    if isinstance(state_user, AuthenticatedMCPUser):
        return state_user

    raise MCPAuthenticationError("No authenticated MCP user is bound to the current request.")
