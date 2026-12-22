"""Twiggy Genie MCP foundation package (Phase 12)."""

from app.mcp.auth import MCPBearerAuthError, authenticate_mcp_bearer_header, parse_bearer_token
from app.mcp.context import (
    AuthenticatedMCPUser,
    MCPAuthenticationError,
    authenticated_mcp_user,
    get_authenticated_mcp_user,
)
from app.mcp.registry import register_tools
from app.mcp.server import MCPAuthASGIApp, create_mcp_server

__all__ = [
    "AuthenticatedMCPUser",
    "MCPAuthASGIApp",
    "MCPAuthenticationError",
    "MCPBearerAuthError",
    "authenticate_mcp_bearer_header",
    "authenticated_mcp_user",
    "create_mcp_server",
    "get_authenticated_mcp_user",
    "parse_bearer_token",
    "register_tools",
]
