"""Authenticated MCP cart tools backed by the Phase 09 Cart Engine and Phase 11 Safety Engine.

All five tools operate strictly on ``get_authenticated_mcp_user().user_id`` and
delegate to ``app.services.cart_service`` so pricing, ownership, locking,
cart versioning, delivery ETA estimation, and dietary/allergen safety rules
stay identical between REST and MCP with zero duplicated business logic.
"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from app.core.config import Settings, get_settings
from app.domain.types import DishId, Quantity
from app.mcp.context import MCPAuthenticationError, get_authenticated_mcp_user
from app.mcp.runtime import (
    SessionOverridesProvider,
    open_request_session,
    resolve_current_time,
)
from app.repositories import CartNotActiveError, CrossRestaurantCartError
from app.schemas.cart import CartDetailResponse
from app.services.cart_service import (
    CartConflictError,
    CartItemNotFoundError,
    DishNotFoundError,
    RestaurantUnavailableError,
    add_cart_item,
    get_cart,
)
from app.services.cart_service import clear_cart as clear_user_cart
from app.services.cart_service import remove_cart_item as remove_user_cart_item
from app.services.cart_service import update_cart_item as update_user_cart_item
from app.services.profile_service import AddressNotFoundError
from app.services.safety_service import SafetyViolationError

logger = logging.getLogger(__name__)

_VIEW_CART_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_ADD_CART_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)
_UPDATE_CART_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_REMOVE_CART_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=False,
)
_CLEAR_CART_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=False,
)


def _format_safety_error(exc: SafetyViolationError) -> ToolError:
    """Return actionable backend safety rejection reasons without internal leakage."""
    codes = ", ".join(sorted({v.code for v in exc.decision.violations}))
    if codes:
        return ToolError(f"Safety policy rejected cart update ({codes}): {exc}")
    return ToolError(f"Safety policy rejected cart update: {exc}")


def register_cart_tools(
    mcp_server: FastMCP,
    *,
    settings: Settings | None = None,
    dependency_overrides_provider: SessionOverridesProvider | None = None,
) -> None:
    """Register the five persistent cart tools on the given FastMCP server."""
    resolved_settings = settings or get_settings()

    @mcp_server.tool(
        name="add_to_cart",
        description=(
            "Add a dish to the authenticated user's active cart (or increment its quantity "
            "if already present). Uses persisted database pricing, enforces the single-"
            "restaurant restriction, checks restaurant availability, and validates backend "
            "dietary/allergen/budget safety rules. Never accepts client prices or user_id."
        ),
        annotations=_ADD_CART_ANNOTATIONS,
        structured_output=True,
    )
    def add_to_cart(
        dish_id: Annotated[
            DishId,
            Field(description="Catalog dish identifier (e.g. 'D0001')."),
        ],
        quantity: Annotated[
            Quantity,
            Field(description="Positive integer quantity to add (1 to 100)."),
        ],
        address_id: Annotated[
            UUID | None,
            Field(
                description=(
                    "Optional UUID of a saved delivery address owned by the caller "
                    "for computing a delivery ETA estimate."
                )
            ),
        ] = None,
    ) -> CartDetailResponse:
        user = get_authenticated_mcp_user()
        now = resolve_current_time(dependency_overrides_provider)

        try:
            with open_request_session(resolved_settings, dependency_overrides_provider) as session:
                return add_cart_item(
                    session,
                    user_id=user.user_id,
                    dish_id=dish_id,
                    quantity=quantity,
                    address_id=address_id,
                    now=now,
                    settings=resolved_settings,
                )
        except SafetyViolationError as exc:
            raise _format_safety_error(exc) from exc
        except (
            DishNotFoundError,
            AddressNotFoundError,
            CrossRestaurantCartError,
            RestaurantUnavailableError,
            CartNotActiveError,
            CartConflictError,
            ValueError,
        ) as exc:
            raise ToolError(str(exc)) from exc
        except (MCPAuthenticationError, ToolError):
            raise
        except Exception as exc:
            logger.exception("MCP add_to_cart failed.")
            raise ToolError("Cart service is temporarily unavailable.") from exc

    @mcp_server.tool(
        name="view_cart",
        description=(
            "Retrieve the authenticated user's current active cart, including line items, "
            "persisted prices, subtotals, cart version, and an optional delivery ETA estimate. "
            "Returns status='EMPTY' when no active cart exists. Read-only."
        ),
        annotations=_VIEW_CART_ANNOTATIONS,
        structured_output=True,
    )
    def view_cart(
        address_id: Annotated[
            UUID | None,
            Field(
                description=(
                    "Optional UUID of a saved delivery address owned by the caller "
                    "for computing a delivery ETA estimate."
                )
            ),
        ] = None,
    ) -> CartDetailResponse:
        user = get_authenticated_mcp_user()
        now = resolve_current_time(dependency_overrides_provider)

        try:
            with open_request_session(resolved_settings, dependency_overrides_provider) as session:
                return get_cart(
                    session,
                    user_id=user.user_id,
                    address_id=address_id,
                    now=now,
                    settings=resolved_settings,
                )
        except AddressNotFoundError as exc:
            raise ToolError(str(exc)) from exc
        except (MCPAuthenticationError, ToolError):
            raise
        except Exception as exc:
            logger.exception("MCP view_cart failed.")
            raise ToolError("Cart service is temporarily unavailable.") from exc

    @mcp_server.tool(
        name="update_cart_item",
        description=(
            "Set the exact quantity of an existing dish in the authenticated user's active "
            "cart. Revalidates the entire projected cart against backend dietary, allergen, "
            "and budget safety rules and rolls back cleanly on rejection."
        ),
        annotations=_UPDATE_CART_ANNOTATIONS,
        structured_output=True,
    )
    def update_cart_item(
        dish_id: Annotated[
            DishId,
            Field(description="Catalog dish identifier already in the cart (e.g. 'D0001')."),
        ],
        quantity: Annotated[
            Quantity,
            Field(description="New positive integer quantity (1 to 100)."),
        ],
    ) -> CartDetailResponse:
        user = get_authenticated_mcp_user()
        now = resolve_current_time(dependency_overrides_provider)

        try:
            with open_request_session(resolved_settings, dependency_overrides_provider) as session:
                return update_user_cart_item(
                    session,
                    user_id=user.user_id,
                    dish_id=dish_id,
                    quantity=quantity,
                    now=now,
                    settings=resolved_settings,
                )
        except SafetyViolationError as exc:
            raise _format_safety_error(exc) from exc
        except (
            CartItemNotFoundError,
            AddressNotFoundError,
            CartNotActiveError,
            CartConflictError,
            ValueError,
        ) as exc:
            raise ToolError(str(exc)) from exc
        except (MCPAuthenticationError, ToolError):
            raise
        except Exception as exc:
            logger.exception("MCP update_cart_item failed.")
            raise ToolError("Cart service is temporarily unavailable.") from exc

    @mcp_server.tool(
        name="remove_cart_item",
        description=(
            "Remove a single dish from the authenticated user's active cart while preserving "
            "cart ownership, version increments, and restaurant association."
        ),
        annotations=_REMOVE_CART_ANNOTATIONS,
        structured_output=True,
    )
    def remove_cart_item(
        dish_id: Annotated[
            DishId,
            Field(description="Catalog dish identifier to remove from the cart (e.g. 'D0001')."),
        ],
    ) -> CartDetailResponse:
        user = get_authenticated_mcp_user()
        now = resolve_current_time(dependency_overrides_provider)

        try:
            with open_request_session(resolved_settings, dependency_overrides_provider) as session:
                return remove_user_cart_item(
                    session,
                    user_id=user.user_id,
                    dish_id=dish_id,
                    now=now,
                    settings=resolved_settings,
                )
        except (
            CartItemNotFoundError,
            AddressNotFoundError,
            CartNotActiveError,
            CartConflictError,
        ) as exc:
            raise ToolError(str(exc)) from exc
        except (MCPAuthenticationError, ToolError):
            raise
        except Exception as exc:
            logger.exception("MCP remove_cart_item failed.")
            raise ToolError("Cart service is temporarily unavailable.") from exc

    @mcp_server.tool(
        name="clear_cart",
        description=(
            "Remove all items from the authenticated user's active cart while keeping the "
            "cart active and preserving ownership and transaction semantics."
        ),
        annotations=_CLEAR_CART_ANNOTATIONS,
        structured_output=True,
    )
    def clear_cart() -> CartDetailResponse:
        user = get_authenticated_mcp_user()
        now = resolve_current_time(dependency_overrides_provider)

        try:
            with open_request_session(resolved_settings, dependency_overrides_provider) as session:
                return clear_user_cart(
                    session,
                    user_id=user.user_id,
                    now=now,
                    settings=resolved_settings,
                )
        except (AddressNotFoundError, CartNotActiveError, CartConflictError) as exc:
            raise ToolError(str(exc)) from exc
        except (MCPAuthenticationError, ToolError):
            raise
        except Exception as exc:
            logger.exception("MCP clear_cart failed.")
            raise ToolError("Cart service is temporarily unavailable.") from exc
