"""Central MCP tool registration hook for Twiggy Genie."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app.core.config import Settings
from app.mcp.runtime import SessionOverridesProvider
from app.mcp.tools import register_discovery_tools


def register_tools(
    mcp_server: FastMCP,
    *,
    settings: Settings | None = None,
    dependency_overrides_provider: SessionOverridesProvider | None = None,
) -> None:
    """Register Twiggy Genie MCP tools on the provided FastMCP instance.

    Phase 13 registers the two read-only discovery tools:
    - ``search_restaurants``
    - ``get_menu``

    Cart, order, and confirmation tools belong to Phases 14–16.
    """
    register_discovery_tools(
        mcp_server,
        settings=settings,
        dependency_overrides_provider=dependency_overrides_provider,
    )
