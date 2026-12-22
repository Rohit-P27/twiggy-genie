"""Tests for deterministic Haversine delivery distance and ETA estimation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.db.models import DeliveryModel, DishModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory
from app.repositories import UserRepository
from app.services.delivery_service import (
    CrossRestaurantDishError,
    InvalidCoordinatesError,
    InvalidDeliverySpeedError,
    InvalidDishSelectionError,
    MissingCoordinatesError,
    calculate_haversine_distance_km,
    calculate_prep_minutes,
    calculate_travel_minutes,
    estimate_delivery,
)
from app.services.profile_service import AddressNotFoundError
from app.services.restaurant_service import RestaurantNotFoundError

_SERVICE_ROOT = Path(__file__).resolve().parents[1]


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def db_session(tmp_path: Path):
    db_url = f"sqlite:///{(tmp_path / 'delivery_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_entities(session: Session):
    users = UserRepository(session)
    alice = users.create(name="Alice", email="alice-d@example.com", password_hash="hash-a")
    bob = users.create(name="Bob", email="bob-d@example.com", password_hash="hash-b")

    # Bengaluru central -> Indiranagar (~5.1 km straight line).
    r1 = RestaurantModel(
        id="R001",
        name="MG Road Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        description="Fresh dosas.",
        lat=12.9716,
        lng=77.5946,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    r2 = RestaurantModel(
        id="R002",
        name="Other Kitchen",
        city="Bengaluru",
        cuisine="North Indian",
        description="Curries.",
        lat=12.9352,
        lng=77.6245,
        rating=4.2,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    d1 = DishModel(
        id="D0001",
        restaurant_id="R001",
        name="Idli",
        veg_type="veg",
        jain_friendly=True,
        spice_level=0,
        allergens=["gluten"],
        price=Decimal("100.00"),
        prep_minutes=12,
        rating=4.4,
    )
    d2 = DishModel(
        id="D0002",
        restaurant_id="R001",
        name="Masala Dosa",
        veg_type="veg",
        jain_friendly=True,
        spice_level=2,
        allergens=["dairy"],
        price=Decimal("160.00"),
        prep_minutes=20,
        rating=4.6,
    )
    d3 = DishModel(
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
    )
    session.add_all([r1, r2, d1, d2, d3])

    alice_addr = users.add_address(
        user_id=alice.id,
        label="Home",
        line1="100 Feet Road",
        city="Bengaluru",
        state="Karnataka",
        pincode="560038",
        lat=12.9784,
        lng=77.6408,
    )
    alice_no_coords = users.add_address(
        user_id=alice.id,
        label="Work",
        line1="No Pin Location",
        city="Bengaluru",
        state="Karnataka",
        pincode="560001",
        lat=None,
        lng=None,
    )
    bob_addr = users.add_address(
        user_id=bob.id,
        label="Bob Home",
        line1="Koramangala",
        city="Bengaluru",
        state="Karnataka",
        pincode="560034",
        lat=12.9352,
        lng=77.6245,
    )
    session.commit()
    return alice, bob, r1, r2, d1, d2, d3, alice_addr, alice_no_coords, bob_addr


# --- Distance calculation tests ---


def test_haversine_identical_known_and_decimal_coordinates() -> None:
    # Identical points -> exactly 0.000 km.
    assert calculate_haversine_distance_km(
        origin_lat=12.9716,
        origin_lng=77.5946,
        dest_lat=12.9716,
        dest_lng=77.5946,
    ) == Decimal("0.000")

    # 1 degree along the equator ≈ 111.195 km (with R=6371.0088 km).
    equator = calculate_haversine_distance_km(
        origin_lat=Decimal("0.0"),
        origin_lng=Decimal("0.0"),
        dest_lat=Decimal("0.0"),
        dest_lng=Decimal("1.0"),
    )
    assert Decimal("111.190") <= equator <= Decimal("111.200")

    # Known pair: Bengaluru MG Road (12.9716, 77.5946) -> Indiranagar (12.9784, 77.6408).
    blr = calculate_haversine_distance_km(
        origin_lat=Decimal("12.9716"),
        origin_lng=Decimal("77.5946"),
        dest_lat=Decimal("12.9784"),
        dest_lng=Decimal("77.6408"),
    )
    assert Decimal("5.000") <= blr <= Decimal("5.120")

    # Long distance: Mumbai -> Delhi (~1,148 km straight line).
    mum_del = calculate_haversine_distance_km(
        origin_lat=19.0760,
        origin_lng=72.8777,
        dest_lat=28.6139,
        dest_lng=77.2090,
    )
    assert Decimal("1140.000") <= mum_del <= Decimal("1160.000")


@pytest.mark.parametrize(
    "lat,lng,exc_type",
    [
        (None, 77.59, MissingCoordinatesError),
        (12.97, None, MissingCoordinatesError),
        (91.0, 77.59, InvalidCoordinatesError),
        (-90.1, 77.59, InvalidCoordinatesError),
        (12.97, 180.5, InvalidCoordinatesError),
        (12.97, -181.0, InvalidCoordinatesError),
        (float("nan"), 77.59, InvalidCoordinatesError),
        (12.97, float("inf"), InvalidCoordinatesError),
        (True, 77.59, InvalidCoordinatesError),
        (12.97, False, InvalidCoordinatesError),
    ],
)
def test_haversine_rejects_missing_and_invalid_coordinates(
    lat: object,
    lng: object,
    exc_type: type[Exception],
) -> None:
    with pytest.raises(exc_type):
        calculate_haversine_distance_km(
            origin_lat=lat,  # type: ignore[arg-type]
            origin_lng=lng,  # type: ignore[arg-type]
            dest_lat=12.97,
            dest_lng=77.59,
        )


# --- Travel time & preparation time tests ---


def test_travel_minutes_rounding_and_speed_validation() -> None:
    assert calculate_travel_minutes(distance_km=Decimal("0.000"), average_speed_kmh=25.0) == 0
    # Very short nonzero distance still rounds up to at least 1 minute.
    assert calculate_travel_minutes(distance_km=Decimal("0.0001"), average_speed_kmh=25.0) == 1
    # 5.06 km at 25 km/h = 12.144 min -> rounds up to 13 min.
    assert calculate_travel_minutes(distance_km=Decimal("5.06"), average_speed_kmh=25.0) == 13
    # Exact division: 10 km at 30 km/h = 20 min.
    assert calculate_travel_minutes(distance_km=Decimal("10.0"), average_speed_kmh=30.0) == 20
    # Longer distance: 15 km at 20 km/h = 45 min.
    assert calculate_travel_minutes(distance_km=Decimal("15.0"), average_speed_kmh=20.0) == 45

    for bad_speed in (0, -10, float("nan"), float("inf"), True, False):
        with pytest.raises(InvalidDeliverySpeedError):
            calculate_travel_minutes(
                distance_km=Decimal("5.0"),
                average_speed_kmh=bad_speed,  # type: ignore[arg-type]
            )

    with pytest.raises(ValidationError, match="delivery_avg_speed_kmh|greater than 0"):
        Settings(delivery_avg_speed_kmh=0)


def test_prep_minutes_uses_max_not_sum(db_session: Session) -> None:
    _, _, _, _, d1, d2, _, _, _, _ = _seed_entities(db_session)
    assert calculate_prep_minutes([d1]) == 12
    # Parallel kitchen preparation: max(12, 20) == 20 (NOT 32).
    assert calculate_prep_minutes([d1, d2]) == 20
    with pytest.raises(InvalidDishSelectionError):
        calculate_prep_minutes([])


# --- End-to-end DB-backed estimate, ownership, and determinism tests ---


def test_estimate_delivery_deterministic_with_injected_clock(db_session: Session) -> None:
    alice, _, r1, _, d1, d2, _, alice_addr, _, _ = _seed_entities(db_session)
    ref_ist = datetime(2026, 12, 23, 12, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    settings = Settings(delivery_avg_speed_kmh=25.0)

    est1 = estimate_delivery(
        db_session,
        restaurant_id=r1.id,
        address_id=alice_addr.id,
        dish_ids=[d1.id, d2.id],
        user_id=alice.id,
        settings=settings,
        calculated_at=ref_ist,
    )
    est2 = estimate_delivery(
        db_session,
        restaurant_id=r1.id,
        address_id=alice_addr.id,
        dish_ids=[d2.id, d1.id],  # order-independent
        user_id=alice.id,
        settings=settings,
        calculated_at=ref_ist,
    )
    assert est1 == est2
    assert est1.restaurant_id == r1.id
    assert est1.address_id == alice_addr.id
    assert est1.distance_method == "haversine_straight_line"
    assert est1.is_estimate is True
    assert "not modeled" in est1.estimate_note.lower()
    assert est1.prep_minutes == 20
    assert est1.travel_minutes == 13
    assert est1.total_eta_minutes == 33
    assert est1.calculated_at == datetime(2026, 12, 23, 6, 30, tzinfo=UTC)
    assert est1.estimated_delivery_at == datetime(2026, 12, 23, 7, 3, tzinfo=UTC)

    # Confirm engine is strictly read-only and creates NO delivery records.
    delivery_count = db_session.scalar(select(func.count()).select_from(DeliveryModel))
    assert delivery_count == 0


def test_estimate_delivery_ownership_and_error_cases(db_session: Session) -> None:
    alice, _, r1, _, d1, _, d3, alice_addr, alice_no_coords, bob_addr = _seed_entities(db_session)

    # Cross-user address access blocked.
    with pytest.raises(AddressNotFoundError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=bob_addr.id,
            dish_ids=[d1.id],
            user_id=alice.id,
        )

    # Missing address & missing restaurant.
    with pytest.raises(AddressNotFoundError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=uuid.uuid4(),
            dish_ids=[d1.id],
            user_id=alice.id,
        )
    with pytest.raises(RestaurantNotFoundError):
        estimate_delivery(
            db_session,
            restaurant_id="R999",
            address_id=alice_addr.id,
            dish_ids=[d1.id],
            user_id=alice.id,
        )

    # Missing address coordinates rejected (never substituted with defaults).
    with pytest.raises(MissingCoordinatesError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=alice_no_coords.id,
            dish_ids=[d1.id],
            user_id=alice.id,
        )

    # Missing dish, empty selection, and cross-restaurant dish rejected.
    with pytest.raises(InvalidDishSelectionError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=alice_addr.id,
            dish_ids=[],
            user_id=alice.id,
        )
    with pytest.raises(InvalidDishSelectionError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=alice_addr.id,
            dish_ids=["D9999"],
            user_id=alice.id,
        )
    with pytest.raises(CrossRestaurantDishError):
        estimate_delivery(
            db_session,
            restaurant_id=r1.id,
            address_id=alice_addr.id,
            dish_ids=[d1.id, d3.id],
            user_id=alice.id,
        )
