"""Central MCP tool registration hook for Twiggy Genie.

Phase 12 establishes the MCP transport and authentication foundation only.
No commerce, placeholder, or mock tools are registered here so ``tools/list``
returns an empty list until Phase 13 introduces real database-backed tools.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP


def register_tools(mcp_server: FastMCP) -> None:
    """Register Twiggy Genie MCP tools on the provided FastMCP instance.

    Intentionally empty in Phase 12:
    - Phase 13: restaurant discovery and menu tools
    - Phase 14: cart management tools
    - Phase 16: order preview, placement, tracking, and cancellation tools
    """
    _ = mcp_server
