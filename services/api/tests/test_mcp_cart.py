"""Phase 14 MCP cart tool tests: Streamable HTTP, safety, ownership, and concurrency."""

from __future__ import annotations

import socket
import threading
import time
import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
import uvicorn
from alembic.config import Config
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from alembic import command
from app.api.dependencies import get_current_time
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.models import CartItemModel, CartModel, DishModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app
from app.repositories import UserRepository

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "mcp-cart-test-only-jwt-secret-key-at-least-32!"
_VALID_PASSWORD = "Correct-Horse-Battery-Staple-42"
_MCP_ACCEPT = "application/json, text/event-stream"
_FIXED_NOW = datetime(2026, 6, 15, 7, 30, tzinfo=UTC)

_EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "update_cart_item",
    "remove_cart_item",
    "clear_cart",
}


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _make_settings() -> Settings:
    return Settings(
        app_env="test",
        jwt_secret_key=SecretStr(_TEST_SECRET),
        jwt_algorithm="HS256",
        jwt_issuer="twiggy-genie-api-test",
        jwt_audience="twiggy-genie-client-test",
        jwt_access_token_expire_minutes=15,
        mcp_enabled=True,
        mcp_path="/mcp",
        mcp_stateless_http=True,
        mcp_json_response=True,
        mcp_allowed_hosts="127.0.0.1:*,localhost:*,testserver",
    )


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": _MCP_ACCEPT,
        "Content-Type": "application/json",
    }


def _call_tool_rpc(
    client: TestClient,
    headers: dict[str, str],
    name: str,
    arguments: dict[str, Any],
    request_id: int = 1,
) -> dict[str, Any]:
    resp = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "result" in body, f"Unexpected JSON-RPC error: {body}"
    return body["result"]


def _result_text(result: dict[str, Any]) -> str:
    return " ".join(c.get("text", "") for c in result.get("content", []))


def _seed_catalog(session: Session) -> None:
    session.add_all(
        [
            RestaurantModel(
                id="R001",
                name="Udupi Palace",
                city="Bengaluru",
                cuisine="South Indian",
                description="Authentic dosas.",
                lat=12.9716,
                lng=77.5946,
                rating=4.7,
                open_hours="08:00-22:00",
                is_open=True,
                price_band=1,
            ),
            RestaurantModel(
                id="R002",
                name="Tandoor Hub",
                city="Bengaluru",
                cuisine="North Indian",
                description="North Indian classics.",
                lat=12.9784,
                lng=77.6408,
                rating=4.5,
                open_hours="11:00-23:00",
                is_open=True,
                price_band=2,
            ),
            RestaurantModel(
                id="R003",
                name="Closed Diner",
                city="Bengaluru",
                cuisine="Cafe",
                description="Temporarily closed.",
                lat=12.9352,
                lng=77.6245,
                rating=4.2,
                open_hours="09:00-22:00",
                is_open=False,
                price_band=1,
            ),
        ]
    )
    session.add_all(
        [
            DishModel(
                id="D0001",
                restaurant_id="R001",
                name="Masala Dosa",
                veg_type="veg",
                jain_friendly=False,
                spice_level=2,
                allergens=["dairy"],
                price=Decimal("120.50"),
                prep_minutes=12,
                rating=4.8,
            ),
            DishModel(
                id="D0002",
                restaurant_id="R001",
                name="Plain Idli",
                veg_type="veg",
                jain_friendly=True,
                spice_level=0,
                allergens=["soy"],
                price=Decimal("80.00"),
                prep_minutes=10,
                rating=4.5,
            ),
            DishModel(
                id="D0003",
                restaurant_id="R001",
                name="Unknown Allergen Dish",
                veg_type="veg",
                jain_friendly=False,
                spice_level=1,
                allergens=[],  # Unknown allergen declaration.
                price=Decimal("95.00"),
                prep_minutes=8,
                rating=4.3,
            ),
            DishModel(
                id="D0004",
                restaurant_id="R001",
                name="Chicken Curry",
                veg_type="nonveg",
                jain_friendly=False,
                spice_level=3,
                allergens=["soy"],
                price=Decimal("260.00"),
                prep_minutes=20,
                rating=4.6,
            ),
            DishModel(
                id="D0005",
                restaurant_id="R002",
                name="Paneer Tikka",
                veg_type="veg",
                jain_friendly=False,
                spice_level=3,
                allergens=["dairy"],
                price=Decimal("240.00"),
                prep_minutes=18,
                rating=4.7,
            ),
            DishModel(
                id="D0006",
                restaurant_id="R003",
                name="Closed Coffee",
                veg_type="veg",
                jain_friendly=True,
                spice_level=0,
                allergens=["dairy"],
                price=Decimal("110.00"),
                prep_minutes=5,
                rating=4.1,
            ),
        ]
    )
    session.commit()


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
def cart_env(tmp_path: Path):
    """Isolated migrated SQLite DB with catalog, two users, profiles, and addresses."""
    db_url = f"sqlite:///{(tmp_path / 'mcp_cart.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)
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
    app.dependency_overrides[get_current_time] = lambda: _FIXED_NOW

    with factory() as session:
        _seed_catalog(session)
        user_repo = UserRepository(session)
        alice = user_repo.create(
            name="Alice Rao",
            email="alice@example.com",
            password_hash=hash_password(_VALID_PASSWORD),
        )
        bob = user_repo.create(
            name="Bob Nair",
            email="bob@example.com",
            password_hash=hash_password(_VALID_PASSWORD),
        )
        alice_addr = user_repo.add_address(
            user_id=alice.id,
            label="Home",
            recipient_name="Alice Rao",
            phone="+919876543210",
            line1="MG Road",
            city="Bengaluru",
            state="Karnataka",
            pincode="560001",
            lat=12.9750,
            lng=77.6050,
            is_default=True,
        )
        bob_addr = user_repo.add_address(
            user_id=bob.id,
            label="Work",
            recipient_name="Bob Nair",
            phone="+919876543211",
            line1="Indiranagar",
            city="Bengaluru",
            state="Karnataka",
            pincode="560038",
            lat=12.9784,
            lng=77.6408,
            is_default=True,
        )
        user_repo.upsert_profile(
            user_id=alice.id,
            dietary_preference="veg",
            allergens=[],
            city="Bengaluru",
            default_budget=Decimal("1000.00"),
            default_address_id=alice_addr.id,
        )
        user_repo.upsert_profile(
            user_id=bob.id,
            dietary_preference="veg",
            allergens=["dairy"],
            city="Bengaluru",
            default_budget=Decimal("500.00"),
            default_address_id=bob_addr.id,
        )
        session.commit()
        alice_token, _ = create_access_token(user_id=alice.id, settings=settings)
        bob_token, _ = create_access_token(user_id=bob.id, settings=settings)

    try:
        yield {
            "app": app,
            "factory": factory,
            "alice": alice,
            "bob": bob,
            "alice_addr": alice_addr,
            "bob_addr": bob_addr,
            "alice_token": alice_token,
            "bob_token": bob_token,
        }
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Tool discovery, schemas & annotations
# ---------------------------------------------------------------------------


def test_tools_list_exposes_all_cart_tools_with_safe_schemas_and_annotations(
    cart_env: dict[str, Any],
) -> None:
    app = cart_env["app"]
    headers = _auth_headers(cart_env["alice_token"])

    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert resp.status_code == 200
        tools = {t["name"]: t for t in resp.json()["result"]["tools"]}

    assert set(tools.keys()) == _EXPECTED_TOOLS

    forbidden_fields = {"user_id", "price", "unit_price", "subtotal", "item_subtotal"}
    for name in ("add_to_cart", "view_cart", "update_cart_item", "remove_cart_item", "clear_cart"):
        props = tools[name]["inputSchema"].get("properties", {})
        assert forbidden_fields.isdisjoint(props.keys()), f"{name} exposed forbidden arg: {props}"

    assert tools["add_to_cart"]["inputSchema"]["required"] == ["dish_id", "quantity"]
    assert "address_id" in tools["add_to_cart"]["inputSchema"]["properties"]
    assert tools["view_cart"]["inputSchema"].get("required", []) == []
    assert "address_id" in tools["view_cart"]["inputSchema"]["properties"]
    assert tools["update_cart_item"]["inputSchema"]["required"] == ["dish_id", "quantity"]
    assert tools["remove_cart_item"]["inputSchema"]["required"] == ["dish_id"]
    assert tools["clear_cart"]["inputSchema"].get("required", []) == []

    # Annotations accurately reflect read-only, destructive, and idempotent semantics.
    assert tools["view_cart"]["annotations"]["readOnlyHint"] is True
    assert tools["view_cart"]["annotations"]["destructiveHint"] is False
    assert tools["view_cart"]["annotations"]["idempotentHint"] is True

    assert tools["add_to_cart"]["annotations"]["readOnlyHint"] is False
    assert tools["add_to_cart"]["annotations"]["idempotentHint"] is False

    assert tools["update_cart_item"]["annotations"]["readOnlyHint"] is False
    assert tools["update_cart_item"]["annotations"]["idempotentHint"] is True

    assert tools["remove_cart_item"]["annotations"]["readOnlyHint"] is False
    assert tools["remove_cart_item"]["annotations"]["destructiveHint"] is True
    assert tools["remove_cart_item"]["annotations"]["idempotentHint"] is False

    assert tools["clear_cart"]["annotations"]["readOnlyHint"] is False
    assert tools["clear_cart"]["annotations"]["destructiveHint"] is True
    assert tools["clear_cart"]["annotations"]["idempotentHint"] is True


# ---------------------------------------------------------------------------
# Real cart lifecycle, Decimal serialization & versioning
# ---------------------------------------------------------------------------


def test_cart_full_lifecycle_decimal_serialization_and_versions(
    cart_env: dict[str, Any],
) -> None:
    app = cart_env["app"]
    headers = _auth_headers(cart_env["alice_token"])

    with TestClient(app) as client:
        # Empty cart.
        empty = _call_tool_rpc(client, headers, "view_cart", {})["structuredContent"]
        assert empty["status"] == "EMPTY"
        assert empty["version"] == 0
        assert empty["subtotal"] == "0.00"
        assert empty["items"] == []
        assert empty["cart_id"] is None

        # Add first dish (creates cart v1, then adds item -> v2 per Phase 09).
        added1 = _call_tool_rpc(
            client, headers, "add_to_cart", {"dish_id": "D0001", "quantity": 1}
        )["structuredContent"]
        assert added1["status"] == "ACTIVE"
        assert added1["restaurant_id"] == "R001"
        assert added1["version"] == 2
        assert added1["subtotal"] == "120.50"
        assert added1["items"][0]["unit_price"] == "120.50"
        assert added1["items"][0]["item_subtotal"] == "120.50"
        assert added1["delivery_estimate"] is not None

        # Increment same dish via add_to_cart.
        added_same = _call_tool_rpc(
            client, headers, "add_to_cart", {"dish_id": "D0001", "quantity": 2}
        )["structuredContent"]
        assert added_same["version"] == 3
        assert len(added_same["items"]) == 1
        assert added_same["items"][0]["quantity"] == 3
        assert added_same["subtotal"] == "361.50"

        # Add second dish from same restaurant.
        added2 = _call_tool_rpc(
            client, headers, "add_to_cart", {"dish_id": "D0002", "quantity": 1}
        )["structuredContent"]
        assert added2["version"] == 4
        assert len(added2["items"]) == 2
        assert added2["subtotal"] == "441.50"

        # View populated cart matches persisted state.
        viewed = _call_tool_rpc(client, headers, "view_cart", {})["structuredContent"]
        assert viewed["cart_id"] == added2["cart_id"]
        assert viewed["subtotal"] == "441.50"
        assert viewed["version"] == 4

        # Update quantity (no-op keeps version; real change increments version).
        noop = _call_tool_rpc(
            client, headers, "update_cart_item", {"dish_id": "D0002", "quantity": 1}
        )["structuredContent"]
        assert noop["version"] == 4

        updated = _call_tool_rpc(
            client, headers, "update_cart_item", {"dish_id": "D0002", "quantity": 2}
        )["structuredContent"]
        assert updated["version"] == 5
        assert updated["subtotal"] == "521.50"

        # Remove one item.
        removed = _call_tool_rpc(client, headers, "remove_cart_item", {"dish_id": "D0002"})[
            "structuredContent"
        ]
        assert removed["version"] == 6
        assert [i["dish_id"] for i in removed["items"]] == ["D0001"]
        assert removed["subtotal"] == "361.50"

        # Clear cart preserves ACTIVE status and increments version.
        cleared = _call_tool_rpc(client, headers, "clear_cart", {})["structuredContent"]
        assert cleared["status"] == "ACTIVE"
        assert cleared["items"] == []
        assert cleared["subtotal"] == "0.00"
        assert cleared["version"] == 7


# ---------------------------------------------------------------------------
# Safety, business rules & rollback guarantees
# ---------------------------------------------------------------------------


def test_safety_and_business_rules_reject_and_rollback(cart_env: dict[str, Any]) -> None:
    app = cart_env["app"]
    factory = cart_env["factory"]
    alice_headers = _auth_headers(cart_env["alice_token"])
    bob_headers = _auth_headers(cart_env["bob_token"])

    with TestClient(app) as client:
        # Dietary violation: Alice is veg, D0004 is nonveg.
        diet_err = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D0004", "quantity": 1}
        )
        assert diet_err.get("isError") is True
        assert "safety policy" in _result_text(diet_err).lower()

        # Allergen violation: Bob excludes dairy, D0001 contains dairy.
        allergen_err = _call_tool_rpc(
            client, bob_headers, "add_to_cart", {"dish_id": "D0001", "quantity": 1}
        )
        assert allergen_err.get("isError") is True
        assert "allergen" in _result_text(allergen_err).lower()

        # Unknown allergen fail-closed: Bob excludes dairy, D0003 has empty allergen list.
        unknown_err = _call_tool_rpc(
            client, bob_headers, "add_to_cart", {"dish_id": "D0003", "quantity": 1}
        )
        assert unknown_err.get("isError") is True
        assert "unknown" in _result_text(unknown_err).lower()

        # Closed restaurant rejected.
        closed_err = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D0006", "quantity": 1}
        )
        assert closed_err.get("isError") is True
        assert "unavailable" in _result_text(closed_err).lower()

        # Missing dish rejected.
        missing_err = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D9999", "quantity": 1}
        )
        assert missing_err.get("isError") is True
        assert "not found" in _result_text(missing_err).lower()

        # Budget violation rejected: 10 x 120.50 = 1205.00 > Alice's 1000.00 budget.
        budget_err = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D0001", "quantity": 10}
        )
        assert budget_err.get("isError") is True
        assert "budget" in _result_text(budget_err).lower()

        # Verify no partial DB rows exist for Alice after rejected additions.
        with factory() as session:
            assert (
                session.scalars(
                    select(CartModel).where(CartModel.user_id == cart_env["alice"].id)
                ).all()
                == []
            )

        # Add valid item for Alice, then test cross-restaurant rejection & rollback.
        ok = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D0001", "quantity": 1}
        )
        assert not ok.get("isError")
        cross_err = _call_tool_rpc(
            client, alice_headers, "add_to_cart", {"dish_id": "D0005", "quantity": 1}
        )
        assert cross_err.get("isError") is True
        assert "r001" in _result_text(cross_err).lower()

        # Verify Alice's cart still contains only D0001 qty 1 (version unchanged at 2).
        after = _call_tool_rpc(client, alice_headers, "view_cart", {})["structuredContent"]
        assert after["version"] == 2
        assert len(after["items"]) == 1
        assert after["items"][0]["dish_id"] == "D0001"

        # Update rollback: switch Alice's profile to exclude dairy after adding D0001.
        with factory() as session:
            UserRepository(session).upsert_profile(
                user_id=cart_env["alice"].id,
                dietary_preference="veg",
                allergens=["dairy"],
                city="Bengaluru",
                default_budget=Decimal("500.00"),
                default_address_id=cart_env["alice_addr"].id,
            )
            session.commit()

        upd_err = _call_tool_rpc(
            client, alice_headers, "update_cart_item", {"dish_id": "D0001", "quantity": 2}
        )
        assert upd_err.get("isError") is True
        assert "safety policy" in _result_text(upd_err).lower()

        # Quantity and version MUST remain unchanged after rolled-back update.
        with factory() as session:
            cart = session.scalar(
                select(CartModel).where(CartModel.user_id == cart_env["alice"].id)
            )
            assert cart is not None
            assert cart.version == 2
            item = session.scalar(select(CartItemModel).where(CartItemModel.cart_id == cart.id))
            assert item is not None
            assert item.quantity == 1


@pytest.mark.parametrize(
    ("tool_name", "bad_args"),
    [
        ("add_to_cart", {"dish_id": "D0001", "quantity": 0}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": -2}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": True}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": 101}),
        ("add_to_cart", {"dish_id": "   ", "quantity": 1}),
        ("add_to_cart", {"dish_id": "INVALID", "quantity": 1}),
        ("update_cart_item", {"dish_id": "D0001", "quantity": 0}),
        ("update_cart_item", {"dish_id": "D0001", "quantity": False}),
        ("remove_cart_item", {"dish_id": "INVALID"}),
    ],
)
def test_cart_tools_reject_invalid_inputs(
    cart_env: dict[str, Any],
    tool_name: str,
    bad_args: dict[str, Any],
) -> None:
    app = cart_env["app"]
    headers = _auth_headers(cart_env["alice_token"])
    with TestClient(app) as client:
        result = _call_tool_rpc(client, headers, tool_name, bad_args)
        assert result.get("isError") is True


# ---------------------------------------------------------------------------
# Authentication, ownership isolation & live official MCP client
# ---------------------------------------------------------------------------


def test_cross_user_address_and_cart_isolation(cart_env: dict[str, Any]) -> None:
    app = cart_env["app"]
    alice_headers = _auth_headers(cart_env["alice_token"])
    bob_headers = _auth_headers(cart_env["bob_token"])
    bob_addr_id = str(cart_env["bob_addr"].id)

    with TestClient(app) as client:
        # Alice cannot attach Bob's address_id when viewing or adding.
        addr_err = _call_tool_rpc(client, alice_headers, "view_cart", {"address_id": bob_addr_id})
        assert addr_err.get("isError") is True
        assert _result_text(addr_err).lower().find("not found") != -1

        add_addr_err = _call_tool_rpc(
            client,
            alice_headers,
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1, "address_id": bob_addr_id},
        )
        assert add_addr_err.get("isError") is True
        assert "not found" in _result_text(add_addr_err).lower()

        # Unknown address returns the same generic error (no existence oracle).
        unknown_addr = _call_tool_rpc(
            client, alice_headers, "view_cart", {"address_id": str(uuid.uuid4())}
        )
        assert unknown_addr.get("isError") is True
        assert _result_text(unknown_addr) == _result_text(addr_err)

        # Populate Bob's cart with D0002; Alice cannot view, update, remove, or clear it.
        bob_add = _call_tool_rpc(
            client, bob_headers, "add_to_cart", {"dish_id": "D0002", "quantity": 2}
        )
        assert not bob_add.get("isError")

        alice_view = _call_tool_rpc(client, alice_headers, "view_cart", {})["structuredContent"]
        assert alice_view["status"] == "EMPTY"

        alice_upd = _call_tool_rpc(
            client, alice_headers, "update_cart_item", {"dish_id": "D0002", "quantity": 5}
        )
        assert alice_upd.get("isError") is True

        alice_rm = _call_tool_rpc(client, alice_headers, "remove_cart_item", {"dish_id": "D0002"})
        assert alice_rm.get("isError") is True

        _call_tool_rpc(client, alice_headers, "clear_cart", {})

        # Bob's cart remains intact.
        bob_view = _call_tool_rpc(client, bob_headers, "view_cart", {})["structuredContent"]
        assert bob_view["subtotal"] == "160.00"
        assert bob_view["items"][0]["dish_id"] == "D0002"
        assert bob_view["items"][0]["quantity"] == 2


def test_official_mcp_client_concurrent_cart_isolation_and_auth(
    cart_env: dict[str, Any],
) -> None:
    app = cart_env["app"]
    alice_token = cart_env["alice_token"]
    bob_token = cart_env["bob_token"]
    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        _wait_for_server(f"http://127.0.0.1:{port}/health")

        # Unauthenticated cart call rejected with 401 + Bearer challenge.
        unauth = httpx.post(
            f"http://127.0.0.1:{port}/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "view_cart", "arguments": {}},
            },
            trust_env=False,
        )
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Bearer"

        async def _cart_flow(token: str, dish_id: str, qty: int) -> tuple[str, str, int]:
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
                await session.initialize()
                listed = await session.list_tools()
                assert {t.name for t in listed.tools} == _EXPECTED_TOOLS

                added = await session.call_tool(
                    "add_to_cart",
                    {"dish_id": dish_id, "quantity": qty},
                )
                assert added.isError is False
                viewed = await session.call_tool("view_cart", {})
                assert viewed.isError is False
                data = viewed.structuredContent
                return data["items"][0]["dish_id"], data["subtotal"], data["items"][0]["quantity"]

        async def _run_concurrent() -> dict[str, tuple[str, str, int]]:
            results: dict[str, tuple[str, str, int]] = {}

            async def _task(label: str, tok: str, dish: str, qty: int) -> None:
                results[label] = await _cart_flow(tok, dish, qty)

            async with anyio.create_task_group() as tg:
                tg.start_soon(_task, "alice", alice_token, "D0001", 2)
                tg.start_soon(_task, "bob", bob_token, "D0002", 3)
            return results

        outcomes = anyio.run(_run_concurrent)
        assert outcomes["alice"] == ("D0001", "241.00", 2)
        assert outcomes["bob"] == ("D0002", "240.00", 3)
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
