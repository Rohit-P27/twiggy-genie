"""Tests for transactional order creation, snapshots, ownership, cancellation, and simulator."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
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
from app.db.models import CartModel, DeliveryModel, DishModel, OrderModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app
from app.repositories import (
    CartRepository,
    InvalidOrderTransitionError,
    OrderConfirmationRepository,
)
from app.services.cart_service import RestaurantUnavailableError
from app.services.delivery_service import MissingCoordinatesError
from app.services.order_lifecycle import transition_order_status
from app.services.order_service import (
    EmptyCartError,
    OrderNotFoundError,
    OrderValidationError,
    create_order_from_cart,
)
from app.services.order_simulator import advance_all_active_orders, advance_order_once
from app.services.profile_service import AddressNotFoundError

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "phase10-order-test-jwt-secret-at-least-32-chars!"
_PASSWORD = "Strong-Phase10-Password-123"
_FIXED_NOW = datetime(2026, 12, 23, 6, 30, tzinfo=UTC)


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def order_env(tmp_path: Path):
    db_url = f"sqlite:///{(tmp_path / 'order_test.db').as_posix()}"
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
            ]
        )
        session.commit()

    try:
        with TestClient(app) as client:
            yield client, factory, settings
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _register(client: TestClient, *, name: str, email: str) -> tuple[uuid.UUID, dict[str, str]]:
    resp = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": _PASSWORD},
    )
    assert resp.status_code == 201
    data = resp.json()
    return uuid.UUID(data["user"]["id"]), {"Authorization": f"Bearer {data['access_token']}"}


def _create_address(
    client: TestClient,
    headers: dict[str, str],
    *,
    line1: str = "100 Feet Road",
    lat: float | None = 12.9784,
    lng: float | None = 77.6408,
) -> uuid.UUID:
    resp = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "label": "Home",
            "recipient_name": "Asha",
            "phone": "+919876543210",
            "line1": line1,
            "city": "Bengaluru",
            "state": "Karnataka",
            "pincode": "560038",
            "lat": lat,
            "lng": lng,
            "is_default": True,
        },
    )
    assert resp.status_code == 201
    return uuid.UUID(resp.json()["id"])


def _seed_confirmation(session: Session, *, user_id: uuid.UUID, suffix: str = "01") -> str:
    cart = CartRepository(session).get_active_for_user(user_id)
    assert cart is not None
    conf_id = f"CNF-ORDTEST{suffix}"
    OrderConfirmationRepository(session).create(
        confirmation_id=conf_id,
        user_id=user_id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=hashlib.sha256(f"token-{conf_id}".encode()).hexdigest(),
        snapshot_subtotal=Decimal("361.25"),
        snapshot_delivery_fee=Decimal("0.00"),
        snapshot_tax_amount=Decimal("0.00"),
        snapshot_total_amount=Decimal("361.25"),
        expires_at=_FIXED_NOW + timedelta(minutes=10),
    )
    session.commit()
    return conf_id


# --- Public boundary check ---


def test_no_public_unrestricted_order_placement_endpoint(order_env) -> None:
    client, _, _ = order_env
    _, headers = _register(client, name="Asha", email="nopost@example.com")
    # POST /api/orders must NOT be exposed in Phase 10.
    resp = client.post("/api/orders", headers=headers, json={})
    assert resp.status_code in {404, 405}


# --- Internal order creation, snapshots, and rollback ---


def test_create_order_from_cart_snapshots_eta_and_cart_conversion(order_env) -> None:
    client, factory, settings = order_env
    user_id, headers = _register(client, name="Asha", email="asha-ord@example.com")
    addr_id = _create_address(client, headers)

    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 2})
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002", "quantity": 1})

    with factory() as session:
        conf_id = _seed_confirmation(session, user_id=user_id)
        created = create_order_from_cart(
            session,
            user_id=user_id,
            address_id=addr_id,
            confirmation_id=conf_id,
            settings=settings,
            now=_FIXED_NOW,
        )
        assert created.status.value == "PLACED"
        assert created.subtotal == Decimal("361.25")  # 2 * 100.50 + 160.25
        assert created.total_amount == Decimal("361.25")
        assert created.delivery is not None
        assert created.delivery.status.value == "PLACED"
        assert created.delivery.prep_minutes == 20
        assert created.delivery.travel_minutes == 13
        assert created.delivery.total_minutes == 33
        assert created.delivery_address.line1 == "100 Feet Road"

        # Original cart is CONVERTED and cannot be reused.
        cart = session.scalar(select(CartModel).where(CartModel.user_id == user_id))
        assert cart is not None and cart.status == "CONVERTED"

    # Mutate menu price/name AND address later; order snapshots must stay immutable.
    with factory() as session:
        dish = session.get(DishModel, "D0001")
        assert dish is not None
        dish.name = "Renamed Idli"
        dish.price = Decimal("999.00")
        session.commit()
    client.put(f"/api/addresses/{addr_id}", headers=headers, json={"line1": "Changed Address"})

    detail = client.get(f"/api/orders/{created.id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    d1_snap = next(i for i in body["items"] if i["dish_id"] == "D0001")
    assert d1_snap["dish_name"] == "Idli"
    assert Decimal(str(d1_snap["unit_price"])) == Decimal("100.50")
    assert body["delivery_address"]["line1"] == "100 Feet Road"

    # User order list returns newest-first paginated orders.
    listed = client.get("/api/orders", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["pagination"]["total"] == 1
    assert listed.json()["items"][0]["id"] == created.id


def test_create_order_failures_roll_back_cleanly(order_env) -> None:
    client, factory, settings = order_env
    alice_id, alice_headers = _register(client, name="Alice", email="alice-rb@example.com")
    bob_id, bob_headers = _register(client, name="Bob", email="bob-rb@example.com")
    alice_addr = _create_address(client, alice_headers)
    alice_no_coord = _create_address(client, alice_headers, lat=None, lng=None)
    bob_addr = _create_address(client, bob_headers)

    # Missing/empty active cart rejected.
    with factory() as session, pytest.raises(EmptyCartError):
        create_order_from_cart(
            session,
            user_id=alice_id,
            address_id=alice_addr,
            confirmation_id="CNF-MISSING01",
            settings=settings,
        )

    client.post("/api/cart/items", headers=alice_headers, json={"dish_id": "D0001", "quantity": 1})
    with factory() as session:
        conf_id = _seed_confirmation(session, user_id=alice_id, suffix="RB1")

        # Wrong confirmation rejected.
        with pytest.raises(OrderValidationError):
            create_order_from_cart(
                session,
                user_id=alice_id,
                address_id=alice_addr,
                confirmation_id="CNF-WRONG0001",
                settings=settings,
            )

        # Unowned address rejected.
        with pytest.raises(AddressNotFoundError):
            create_order_from_cart(
                session,
                user_id=alice_id,
                address_id=bob_addr,
                confirmation_id=conf_id,
                settings=settings,
            )

        # Missing coordinates roll back without creating order or converting cart.
        with pytest.raises(MissingCoordinatesError):
            create_order_from_cart(
                session,
                user_id=alice_id,
                address_id=alice_no_coord,
                confirmation_id=conf_id,
                settings=settings,
            )

        # Closed restaurant rejected.
        rest = session.get(RestaurantModel, "R001")
        assert rest is not None
        rest.is_open = False
        session.commit()
        with pytest.raises(RestaurantUnavailableError):
            create_order_from_cart(
                session,
                user_id=alice_id,
                address_id=alice_addr,
                confirmation_id=conf_id,
                settings=settings,
            )

        # Verify ZERO orders/deliveries were created and Alice's cart stayed ACTIVE.
        assert session.scalar(select(func.count()).select_from(OrderModel)) == 0
        assert session.scalar(select(func.count()).select_from(DeliveryModel)) == 0
        cart = CartRepository(session).get_active_for_user(alice_id)
        assert cart is not None and cart.status == "ACTIVE"
        assert bob_id != alice_id


# --- Ownership, cancellation, lifecycle, and deterministic simulator ---


def test_ownership_and_cancellation_rules(order_env) -> None:
    client, factory, settings = order_env
    alice_id, alice_headers = _register(client, name="Alice", email="alice-o@example.com")
    _, bob_headers = _register(client, name="Bob", email="bob-o@example.com")
    addr_id = _create_address(client, alice_headers)

    # Unauthenticated rejected.
    assert client.get("/api/orders").status_code == 401
    assert client.post("/api/orders/ORD-123456/cancel").status_code == 401

    client.post("/api/cart/items", headers=alice_headers, json={"dish_id": "D0001", "quantity": 1})
    with factory() as session:
        conf1 = _seed_confirmation(session, user_id=alice_id, suffix="C1")
        order1 = create_order_from_cart(
            session,
            user_id=alice_id,
            address_id=addr_id,
            confirmation_id=conf1,
            settings=settings,
            now=_FIXED_NOW,
        )

    # Bob cannot list, read, or cancel Alice's order.
    assert client.get("/api/orders", headers=bob_headers).json()["items"] == []
    assert client.get(f"/api/orders/{order1.id}", headers=bob_headers).status_code == 404
    assert client.post(f"/api/orders/{order1.id}/cancel", headers=bob_headers).status_code == 404

    # Alice cancels PLACED order with reason -> order and delivery both CANCELLED.
    cancelled = client.post(
        f"/api/orders/{order1.id}/cancel",
        headers=alice_headers,
        json={"reason": "Ordered by mistake"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["delivery"]["status"] == "CANCELLED"
    assert cancelled.json()["cancellation_reason"] == "Ordered by mistake"
    assert cancelled.json()["delivery"]["cancelled_at"] is not None

    # Double-cancel rejected cleanly with 409.
    again = client.post(f"/api/orders/{order1.id}/cancel", headers=alice_headers)
    assert again.status_code == 409

    # Simulator must NOT advance CANCELLED order.
    with factory() as session:
        sim_res = advance_order_once(session, order_id=order1.id, now=_FIXED_NOW)
        assert sim_res.advanced is False
        assert sim_res.new_status == "CANCELLED"

    # Progressed (ACCEPTED) order cannot be cancelled by user.
    client.post("/api/cart/items", headers=alice_headers, json={"dish_id": "D0002", "quantity": 1})
    with factory() as session:
        conf2 = _seed_confirmation(session, user_id=alice_id, suffix="C2")
        order2 = create_order_from_cart(
            session,
            user_id=alice_id,
            address_id=addr_id,
            confirmation_id=conf2,
            settings=settings,
            now=_FIXED_NOW,
        )
        advance_order_once(session, order_id=order2.id, now=_FIXED_NOW + timedelta(minutes=1))

    blocked = client.post(f"/api/orders/{order2.id}/cancel", headers=alice_headers)
    assert blocked.status_code == 409


def test_simulator_full_deterministic_progression_and_terminal_idempotency(order_env) -> None:
    client, factory, settings = order_env
    user_id, headers = _register(client, name="Sim", email="sim@example.com")
    addr_id = _create_address(client, headers)

    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    with factory() as session:
        conf_id = _seed_confirmation(session, user_id=user_id, suffix="S1")
        order = create_order_from_cart(
            session,
            user_id=user_id,
            address_id=addr_id,
            confirmation_id=conf_id,
            settings=settings,
            now=_FIXED_NOW,
        )

    expected_sequence = ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    with factory() as session:
        for idx, expected in enumerate(expected_sequence, start=1):
            results = advance_all_active_orders(
                session,
                now=_FIXED_NOW + timedelta(minutes=idx * 5),
            )
            assert len(results) == 1
            assert results[0].advanced is True
            assert results[0].new_status == expected

        # Repeated advancement after DELIVERED is a safe idempotent no-op.
        noop = advance_order_once(session, order_id=order.id, now=_FIXED_NOW + timedelta(hours=1))
        assert noop.advanced is False
        assert noop.previous_status == "DELIVERED"
        assert noop.new_status == "DELIVERED"

        assert advance_all_active_orders(session, now=_FIXED_NOW + timedelta(hours=1)) == []

        # Backward / invalid transition rejected by centralized state machine.
        with pytest.raises(InvalidOrderTransitionError):
            transition_order_status(
                session,
                order_id=order.id,
                user_id=user_id,
                target_status="PLACED",
            )

        with pytest.raises(OrderNotFoundError):
            advance_order_once(session, order_id="ORD-NONEXISTENT")

    fetched = client.get(f"/api/orders/{order.id}", headers=headers).json()
    assert fetched["status"] == "DELIVERED"
    assert fetched["delivery"]["status"] == "DELIVERED"
    assert fetched["delivery"]["accepted_at"] is not None
    assert fetched["delivery"]["preparing_at"] is not None
    assert fetched["delivery"]["out_for_delivery_at"] is not None
    assert fetched["delivery"]["delivered_at"] is not None
