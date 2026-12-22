"""Tests for the authenticated persistent cart engine, pricing, versioning, and ETA."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from alembic import command
from app.api.dependencies import get_current_time
from app.core.config import Settings
from app.db.models import DeliveryModel, DishModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "phase09-cart-test-jwt-secret-at-least-32-chars!"
_PASSWORD = "Strong-Phase09-Password-123"
_FIXED_NOW = datetime(2026, 12, 23, 6, 30, tzinfo=UTC)


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def cart_env(tmp_path: Path):
    db_url = f"sqlite:///{(tmp_path / 'cart_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)

    @event.listens_for(engine, "connect")
    def _set_busy_timeout(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    factory = create_session_factory(engine)
    settings = Settings(
        app_env="test",
        jwt_secret_key=SecretStr(_TEST_SECRET),
        delivery_avg_speed_kmh=25.0,
    )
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
        session.add_all(
            [
                RestaurantModel(
                    id="R001",
                    name="MG Road Kitchen",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Open restaurant.",
                    lat=12.9716,
                    lng=77.5946,
                    rating=4.5,
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=2,
                ),
                RestaurantModel(
                    id="R002",
                    name="Second Open Kitchen",
                    city="Bengaluru",
                    cuisine="North Indian",
                    description="Different open restaurant.",
                    lat=12.9352,
                    lng=77.6245,
                    rating=4.2,
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=2,
                ),
                RestaurantModel(
                    id="R003",
                    name="Closed Kitchen",
                    city="Bengaluru",
                    cuisine="Chinese",
                    description="Operationally closed.",
                    lat=12.9716,
                    lng=77.5946,
                    rating=4.0,
                    open_hours="10:00-23:00",
                    is_open=False,
                    price_band=2,
                ),
                DishModel(
                    id="D0001",
                    restaurant_id="R001",
                    name="Idli",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=0,
                    allergens=["gluten"],
                    price=Decimal("100.50"),
                    prep_minutes=12,
                    rating=4.4,
                ),
                DishModel(
                    id="D0002",
                    restaurant_id="R001",
                    name="Masala Dosa",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    allergens=["dairy"],
                    price=Decimal("160.25"),
                    prep_minutes=20,
                    rating=4.6,
                ),
                DishModel(
                    id="D0003",
                    restaurant_id="R002",
                    name="Naan",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=0,
                    allergens=["gluten"],
                    price=Decimal("80.00"),
                    prep_minutes=15,
                    rating=4.2,
                ),
                DishModel(
                    id="D0004",
                    restaurant_id="R003",
                    name="Noodles",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=["soy"],
                    price=Decimal("140.00"),
                    prep_minutes=14,
                    rating=4.0,
                ),
            ]
        )
        session.commit()

    try:
        with TestClient(app) as client:
            yield client, factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _auth(client: TestClient, *, name: str, email: str) -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": _PASSWORD},
    )
    assert resp.status_code == 201
    return resp.json()["user"]["id"], {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_address(
    client: TestClient,
    headers: dict[str, str],
    *,
    lat: float | None = 12.9784,
    lng: float | None = 77.6408,
    is_default: bool = True,
) -> str:
    resp = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "label": "Home",
            "recipient_name": "Asha",
            "phone": "+919876543210",
            "line1": "100 Feet Road",
            "city": "Bengaluru",
            "state": "Karnataka",
            "pincode": "560038",
            "lat": lat,
            "lng": lng,
            "is_default": is_default,
        },
    )
    assert resp.status_code == 201
    return resp.json()["id"]


# --- Basic lifecycle, decimal math, versioning, and no-op behavior ---


def test_cart_full_lifecycle_decimal_totals_and_versioning(cart_env) -> None:
    client, factory = cart_env
    _, headers = _auth(client, name="Asha", email="asha-cart@example.com")

    # Unauthenticated requests rejected.
    assert client.get("/api/cart").status_code == 401
    assert (
        client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}).status_code == 401
    )

    # Initially empty (no fake restaurant or fake ETA).
    empty = client.get("/api/cart", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["status"] == "EMPTY"
    assert empty.json()["version"] == 0
    assert empty.json()["items"] == []
    assert Decimal(str(empty.json()["subtotal"])) == Decimal("0.00")
    assert empty.json()["delivery_estimate"] is None

    # First add creates ACTIVE cart (v1) and adds item (v2).
    r1 = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 2})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["status"] == "ACTIVE"
    assert b1["restaurant_id"] == "R001"
    assert b1["version"] == 2
    assert Decimal(str(b1["subtotal"])) == Decimal("201.00")

    # Adding same dish increments existing row (no duplicate) and bumps version by 1.
    r2 = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    b2 = r2.json()
    assert len(b2["items"]) == 1
    assert b2["items"][0]["quantity"] == 3
    assert Decimal(str(b2["items"][0]["item_subtotal"])) == Decimal("301.50")
    assert b2["version"] == 3

    # Adding second dish from same restaurant keeps Decimal math exact.
    r3 = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002", "quantity": 2})
    b3 = r3.json()
    assert b3["version"] == 4
    assert Decimal(str(b3["subtotal"])) == Decimal("622.00")  # 301.50 + 320.50

    # No-op PATCH with same quantity leaves version unchanged.
    noop = client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 3})
    assert noop.status_code == 200
    assert noop.json()["version"] == 4

    # Real PATCH updates quantity and increments version by 1.
    upd = client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 1})
    assert upd.status_code == 200
    assert upd.json()["version"] == 5
    assert Decimal(str(upd.json()["subtotal"])) == Decimal("421.00")  # 100.50 + 320.50

    # Remove single item keeps restaurant and bumps version.
    rem = client.delete("/api/cart/items/D0002", headers=headers)
    assert rem.status_code == 200
    assert rem.json()["version"] == 6
    assert rem.json()["restaurant_id"] == "R001"
    assert len(rem.json()["items"]) == 1

    # Remove last item keeps ACTIVE cart with restaurant preserved.
    rem_last = client.delete("/api/cart/items/D0001", headers=headers)
    assert rem_last.status_code == 200
    assert rem_last.json()["status"] == "ACTIVE"
    assert rem_last.json()["restaurant_id"] == "R001"
    assert rem_last.json()["items"] == []
    assert Decimal(str(rem_last.json()["subtotal"])) == Decimal("0.00")
    assert rem_last.json()["version"] == 7

    # Clearing already-empty cart is a no-op (version unchanged).
    clear_noop = client.delete("/api/cart", headers=headers)
    assert clear_noop.status_code == 200
    assert clear_noop.json()["version"] == 7

    # Re-add and clear non-empty cart -> version increments once.
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    cleared = client.delete("/api/cart", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["status"] == "ACTIVE"
    assert cleared.json()["restaurant_id"] == "R001"
    assert cleared.json()["items"] == []
    assert cleared.json()["version"] == 9

    # Ensure zero DeliveryModel rows were ever created by cart operations.
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(DeliveryModel)) == 0


# --- Restaurant isolation, ownership, validation, and pricing security ---


def test_restaurant_isolation_closed_rejection_and_price_refresh(cart_env) -> None:
    client, factory = cart_env
    _, headers = _auth(client, name="Raj", email="raj-cart@example.com")

    # Closed restaurant rejected with 409.
    closed = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0004", "quantity": 1}
    )
    assert closed.status_code == 409

    # Missing dish -> 404.
    assert (
        client.post(
            "/api/cart/items", headers=headers, json={"dish_id": "D9999", "quantity": 1}
        ).status_code
        == 404
    )

    # Add dish from R001, then reject dish from R002 (version unchanged).
    ok = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    assert ok.status_code == 200
    v = ok.json()["version"]

    cross = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0003", "quantity": 1}
    )
    assert cross.status_code == 409
    assert client.get("/api/cart", headers=headers).json()["version"] == v

    # When DB dish price changes, adding the dish again uses the current persisted price.
    with factory() as session:
        dish = session.get(DishModel, "D0001")
        assert dish is not None
        dish.price = Decimal("120.00")
        session.commit()

    refreshed = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
    ).json()
    assert refreshed["items"][0]["quantity"] == 2
    assert Decimal(str(refreshed["items"][0]["unit_price"])) == Decimal("120.00")
    assert Decimal(str(refreshed["subtotal"])) == Decimal("240.00")


def test_cross_user_isolation_and_rejected_client_fields(cart_env) -> None:
    client, _ = cart_env
    _, alice_headers = _auth(client, name="Alice", email="alice-c@example.com")
    _, bob_headers = _auth(client, name="Bob", email="bob-c@example.com")

    alice_addr = _create_address(client, alice_headers)
    client.post("/api/cart/items", headers=alice_headers, json={"dish_id": "D0001", "quantity": 1})

    # Bob sees only his own empty cart and cannot patch/delete Alice's item.
    assert client.get("/api/cart", headers=bob_headers).json()["items"] == []
    assert (
        client.patch("/api/cart/items/D0001", headers=bob_headers, json={"quantity": 5}).status_code
        == 404
    )
    assert client.delete("/api/cart/items/D0001", headers=bob_headers).status_code == 404
    # Bob cannot select Alice's address for delivery estimate.
    assert client.get(f"/api/cart?address_id={alice_addr}", headers=bob_headers).status_code == 404

    # Client-supplied price, user_id, restaurant_id, invalid/bool quantities rejected with 422.
    for bad in (
        {"dish_id": "D0001", "quantity": 1, "unit_price": "1.00"},
        {"dish_id": "D0001", "quantity": 1, "user_id": str(uuid.uuid4())},
        {"dish_id": "D0001", "quantity": 1, "restaurant_id": "R001"},
        {"dish_id": "D0001", "quantity": 0},
        {"dish_id": "D0001", "quantity": -2},
        {"dish_id": "D0001", "quantity": True},
        {"dish_id": "D0001", "quantity": False},
        {"dish_id": "D0001", "quantity": 101},
    ):
        assert client.post("/api/cart/items", headers=alice_headers, json=bad).status_code == 422


# --- Delivery Engine integration & concurrency tests ---


def test_cart_delivery_estimate_integration(cart_env) -> None:
    client, _ = cart_env
    _, headers = _auth(client, name="Meera", email="meera-eta@example.com")

    # Add two dishes (prep 12 and 20 -> max 20). No address yet -> no estimate.
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    no_addr = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0002", "quantity": 1}
    ).json()
    assert no_addr["delivery_address"] is None
    assert no_addr["delivery_estimate"] is None

    # Create default address WITH coordinates -> real Phase 08 Haversine ETA returned.
    addr_id = _create_address(client, headers, lat=12.9784, lng=77.6408, is_default=True)
    with_eta = client.get("/api/cart", headers=headers).json()
    assert with_eta["delivery_address"]["id"] == addr_id
    est = with_eta["delivery_estimate"]
    assert est is not None
    assert est["prep_minutes"] == 20
    assert est["travel_minutes"] == 13
    assert est["total_eta_minutes"] == 33
    assert est["distance_method"] == "haversine_straight_line"
    assert est["is_estimate"] is True

    # Address WITHOUT coordinates -> unavailable reason returned (NOT a fake 0-min estimate).
    no_coord_id = _create_address(client, headers, lat=None, lng=None, is_default=False)
    missing = client.get(f"/api/cart?address_id={no_coord_id}", headers=headers).json()
    assert missing["delivery_estimate"] is None
    assert missing["delivery_estimate_unavailable_reason"] is not None

    # Clearing cart suppresses estimate even with a valid default address.
    cleared = client.delete("/api/cart", headers=headers).json()
    assert cleared["delivery_estimate"] is None


def test_concurrent_same_dish_adds_do_not_duplicate_rows(cart_env) -> None:
    client, _ = cart_env
    _, headers = _auth(client, name="Race", email="race-cart@example.com")

    barrier = threading.Barrier(2)
    statuses: list[int] = []
    lock = threading.Lock()

    def _add() -> None:
        barrier.wait(timeout=5)
        resp = client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        )
        with lock:
            statuses.append(resp.status_code)

    t1 = threading.Thread(target=_add)
    t2 = threading.Thread(target=_add)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    # Either both serialize cleanly (200, 200) or one hits conflict safely (200, 409).
    assert all(code in {200, 409} for code in statuses)
    assert 200 in statuses
    cart = client.get("/api/cart", headers=headers).json()
    assert len(cart["items"]) == 1
    expected_qty = statuses.count(200)
    assert cart["items"][0]["quantity"] == expected_qty
