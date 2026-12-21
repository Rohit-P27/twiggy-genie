"""Tests for SQLAlchemy ORM constraints, repositories, sessions, and Alembic migrations."""

from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.db.base import Base, utc_now
from app.db.models import (
    CartItemModel,
    DeliveryModel,
    DishModel,
    OrderConfirmationModel,
    OrderItemModel,
    OrderModel,
    RestaurantModel,
    UserModel,
)
from app.db.session import (
    DatabaseConfigurationError,
    create_db_engine,
    create_session_factory,
    get_engine,
)
from app.repositories import (
    CartNotActiveError,
    CartRepository,
    CrossRestaurantCartError,
    DeliveryRepository,
    DishRepository,
    InvalidOrderTransitionError,
    OrderConfirmationRepository,
    OrderRepository,
    OwnershipIntegrityError,
    UserRepository,
)
from app.schemas import DishSource, RestaurantSource
from app.services import transition_order_status

_SERVICE_ROOT = Path(__file__).resolve().parents[1]


def _build_alembic_config(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def db_session(tmp_path: Path):
    """Provide a migrated temporary SQLite database session with FK enforcement."""
    db_path = tmp_path / "test_twiggy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    command.upgrade(_build_alembic_config(db_url), "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_restaurant_and_dish(
    session: Session,
    *,
    rid: str = "R001",
    did: str = "D0001",
    price: str = "150.50",
) -> tuple[RestaurantModel, DishModel]:
    rest_repo = RestaurantModel(
        id=rid,
        name="Spice Hub 1",
        city="Bengaluru",
        cuisine="South Indian",
        description="South Indian favourites in Bengaluru, cooked fresh.",
        lat=12.9716,
        lng=77.5946,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    dish = DishModel(
        id=did,
        restaurant_id=rid,
        name="Masala Dosa",
        veg_type="veg",
        jain_friendly=True,
        spice_level=0,
        allergens=["dairy"],
        price=Decimal(price),
        prep_minutes=15,
        rating=4.3,
    )
    session.add_all([rest_repo, dish])
    session.flush()
    return rest_repo, dish


def test_alembic_metadata_and_roundtrip_migration(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg = _build_alembic_config(db_url)

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    expected = set(Base.metadata.tables.keys())
    assert expected <= tables
    assert len(expected) == 11

    command.downgrade(cfg, "base")
    engine = create_db_engine(db_url)
    try:
        remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()
    assert remaining == set()

    command.upgrade(cfg, "head")


def test_get_engine_raises_when_database_url_missing() -> None:
    settings = Settings(database_url=None)
    with pytest.raises(DatabaseConfigurationError, match="DATABASE_URL"):
        get_engine(settings)


def test_user_email_uniqueness_and_address_constraints(db_session: Session) -> None:
    repo = UserRepository(db_session)
    user = repo.create(name="Asha", email="Asha@Example.COM", password_hash="hashed-secret-1")
    assert user.email == "asha@example.com"
    db_session.commit()

    # Duplicate email (case-insensitive via normalization) rejected.
    with pytest.raises(IntegrityError):
        repo.create(name="Duplicate", email="asha@example.com", password_hash="hashed-secret-2")
        db_session.flush()
    db_session.rollback()

    # Half-specified coordinates rejected by DB check constraint.
    with pytest.raises(IntegrityError):
        repo.add_address(
            user_id=user.id,
            line1="12 MG Road",
            city="Bengaluru",
            state="Karnataka",
            pincode="560001",
            lat=12.97,
            lng=None,
        )
    db_session.rollback()

    # Default address swap enforces at most one default per user safely.
    addr1 = repo.add_address(
        user_id=user.id,
        line1="12 MG Road",
        city="Bengaluru",
        state="Karnataka",
        pincode="560001",
        is_default=True,
    )
    addr2 = repo.add_address(
        user_id=user.id,
        line1="45 Indiranagar",
        city="Bengaluru",
        state="Karnataka",
        pincode="560038",
        is_default=True,
    )
    db_session.commit()
    db_session.refresh(addr1)
    assert addr1.is_default is False
    assert addr2.is_default is True

    # Profile one-to-one + Decimal default_budget preserved.
    profile = repo.upsert_profile(
        user_id=user.id,
        dietary_preference="jain",
        allergens=["peanut"],
        city="Bengaluru",
        default_budget=Decimal("350.50"),
        default_address_id=addr2.id,
    )
    assert profile.default_budget == Decimal("350.50")


def test_user_scoping_prevents_cross_user_access(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    alice = users.create(name="Alice", email="alice@example.com", password_hash="hash-a")
    bob = users.create(name="Bob", email="bob@example.com", password_hash="hash-b")
    addr = users.add_address(
        user_id=alice.id,
        line1="10 Park St",
        city="Kolkata",
        state="WB",
        pincode="700016",
    )
    _seed_restaurant_and_dish(db_session)
    cart = carts.create_cart(user_id=alice.id, restaurant_id="R001")
    db_session.commit()

    assert users.get_address_for_user(user_id=bob.id, address_id=addr.id) is None
    assert carts.get_by_id_for_user(user_id=bob.id, cart_id=cart.id) is None
    assert carts.get_active_for_user(bob.id) is None
    assert carts.get_by_id_for_user(user_id=alice.id, cart_id=cart.id) is not None


def test_cart_repeated_dish_increments_and_blocks_cross_restaurant(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    user = users.create(name="Raj", email="raj@example.com", password_hash="hash-r")
    _, dish1 = _seed_restaurant_and_dish(db_session, rid="R001", did="D0001", price="125.50")
    _, dish2 = _seed_restaurant_and_dish(db_session, rid="R002", did="D0026", price="200.00")

    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    item1 = carts.add_or_increment_item(cart=cart, dish=dish1, quantity=2)
    assert item1.quantity == 2
    assert item1.item_subtotal == Decimal("251.00")
    assert cart.version == 2

    # Repeated add increments existing row quantity and bumps cart version.
    item_again = carts.add_or_increment_item(cart=cart, dish=dish1, quantity=1)
    assert item_again.id == item1.id
    assert item_again.quantity == 3
    assert item_again.item_subtotal == Decimal("376.50")
    assert cart.version == 3

    # Dish from another restaurant is rejected.
    with pytest.raises(CrossRestaurantCartError):
        carts.add_or_increment_item(cart=cart, dish=dish2, quantity=1)

    # Second ACTIVE cart for same user violates partial unique index.
    with pytest.raises(IntegrityError):
        carts.create_cart(user_id=user.id, restaurant_id="R002")
    db_session.rollback()


def test_order_snapshots_survive_menu_change_and_delivery_linked(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)
    orders = OrderRepository(db_session)
    deliveries = DeliveryRepository(db_session)

    user = users.create(name="Meera", email="meera@example.com", password_hash="hash-m")
    _, dish = _seed_restaurant_and_dish(db_session, price="200.00")
    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    carts.add_or_increment_item(cart=cart, dish=dish, quantity=2)

    now = utc_now()
    token_hash = hashlib.sha256(b"raw-confirmation-secret").hexdigest()
    confs.create(
        confirmation_id="CNF-ORDER0001",
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=token_hash,
        snapshot_subtotal=Decimal("400.00"),
        snapshot_delivery_fee=Decimal("40.00"),
        snapshot_tax_amount=Decimal("20.00"),
        snapshot_total_amount=Decimal("460.00"),
        expires_at=now + timedelta(minutes=10),
    )

    order = OrderModel(
        id="ORD-20261222-01",
        user_id=user.id,
        restaurant_id="R001",
        confirmation_id="CNF-ORDER0001",
        status="PLACED",
        subtotal=Decimal("400.00"),
        delivery_fee=Decimal("40.00"),
        tax_amount=Decimal("20.00"),
        total_amount=Decimal("460.00"),
        delivery_line1="22 Church St",
        delivery_city="Bengaluru",
        delivery_state="Karnataka",
        delivery_pincode="560001",
    )
    items = [
        OrderItemModel(
            dish_id=dish.id,
            dish_name=dish.name,
            quantity=2,
            unit_price=Decimal("200.00"),
            item_subtotal=Decimal("400.00"),
        )
    ]
    orders.create(order=order, items=items)
    deliveries.create(
        DeliveryModel(
            order_id=order.id,
            status="PLACED",
            prep_minutes=15,
            travel_minutes=15,
            total_minutes=30,
        )
    )
    db_session.commit()

    # Mutate menu price/name afterward; historical order snapshot must stay intact.
    dish.name = "Renamed Dosa"
    dish.price = Decimal("999.00")
    db_session.commit()

    fetched = orders.get_by_id_for_user(user_id=user.id, order_id=order.id)
    assert fetched is not None
    assert fetched.items[0].dish_name == "Masala Dosa"
    assert fetched.items[0].unit_price == Decimal("200.00")
    assert fetched.total_amount == Decimal("460.00")
    assert fetched.delivery is not None
    assert fetched.delivery.total_minutes == 30

    # User scoping: another user cannot read the order or delivery.
    other_id = uuid.uuid4()
    assert orders.get_by_id_for_user(user_id=other_id, order_id=order.id) is None
    assert deliveries.get_by_order_id_for_user(user_id=other_id, order_id=order.id) is None


def test_confirmation_single_use_and_expiry_enforced(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)

    user = users.create(name="Dev", email="dev@example.com", password_hash="hash-d")
    other = users.create(name="Eve", email="eve@example.com", password_hash="hash-e")
    _seed_restaurant_and_dish(db_session)
    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    now = utc_now()
    good_hash = hashlib.sha256(b"confirm-token-1").hexdigest()

    confs.create(
        confirmation_id="CNF-SINGLE001",
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=good_hash,
        snapshot_subtotal=Decimal("100.00"),
        snapshot_delivery_fee=Decimal("0.00"),
        snapshot_tax_amount=Decimal("0.00"),
        snapshot_total_amount=Decimal("100.00"),
        expires_at=now + timedelta(minutes=5),
    )
    db_session.commit()

    # Wrong user, wrong token hash, wrong cart version, or expired time all fail.
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=other.id,
            cart_id=cart.id,
            cart_version=cart.version,
            token_hash=good_hash,
            now=now,
        )
        is False
    )
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            token_hash=hashlib.sha256(b"wrong").hexdigest(),
            now=now,
        )
        is False
    )
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version + 1,
            token_hash=good_hash,
            now=now,
        )
        is False
    )
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            token_hash=good_hash,
            now=now + timedelta(minutes=6),
        )
        is False
    )

    # First valid consumption succeeds; second fails atomically (single-use).
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            token_hash=good_hash,
            now=now,
        )
        is True
    )
    assert (
        confs.consume_atomically(
            confirmation_id="CNF-SINGLE001",
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            token_hash=good_hash,
            now=now,
        )
        is False
    )


def test_orphan_dish_fk_and_negative_spice_rejected(db_session: Session) -> None:
    with pytest.raises(IntegrityError):
        db_session.add(
            DishModel(
                id="D9999",
                restaurant_id="R999",
                name="Ghost Dish",
                veg_type="veg",
                jain_friendly=False,
                spice_level=1,
                allergens=[],
                price=Decimal("100.00"),
                prep_minutes=10,
                rating=4.0,
            )
        )
        db_session.flush()
    db_session.rollback()

    _seed_restaurant_and_dish(db_session)
    with pytest.raises(IntegrityError):
        db_session.add(
            DishModel(
                id="D0002",
                restaurant_id="R001",
                name="Bad Spice",
                veg_type="veg",
                jain_friendly=False,
                spice_level=-1,
                allergens=[],
                price=Decimal("100.00"),
                prep_minutes=10,
                rating=4.0,
            )
        )
        db_session.flush()
    db_session.rollback()


def test_dish_repository_filters_and_restaurant_upsert(db_session: Session) -> None:
    from app.repositories import RestaurantRepository

    rest_repo = RestaurantRepository(db_session)
    dish_repo = DishRepository(db_session)

    r_src = RestaurantSource(
        id="R001",
        name="South Kitchen 1",
        city="Bengaluru",
        cuisine="South Indian",
        description="Fresh.",
        lat=12.97,
        lng=77.59,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    assert rest_repo.upsert_many([r_src]).inserted == 1
    assert rest_repo.upsert_many([r_src]).unchanged == 1

    d_src = DishSource(
        id="D0001",
        restaurant_id="R001",
        name="Idli",
        veg_type="veg",
        jain_friendly=True,
        spice_level=0,
        allergens=[],
        price=Decimal("80.00"),
        prep_minutes=10,
        rating=4.4,
    )
    assert dish_repo.upsert_many([d_src]).inserted == 1
    filtered = dish_repo.list_for_restaurant("R001", jain_friendly=True, max_price=Decimal("100"))
    assert [d.id for d in filtered] == ["D0001"]
    assert len(list(db_session.scalars(select(DishModel)).all())) == 1


def test_cross_user_default_address_blocked_in_repo_and_db(db_session: Session) -> None:
    users = UserRepository(db_session)
    alice = users.create(name="Alice", email="alice@example.com", password_hash="hash-a")
    bob = users.create(name="Bob", email="bob@example.com", password_hash="hash-b")
    bob_addr = users.add_address(
        user_id=bob.id,
        line1="99 Brigade Rd",
        city="Bengaluru",
        state="Karnataka",
        pincode="560025",
    )
    alice_profile = users.upsert_profile(user_id=alice.id, dietary_preference="veg")
    db_session.commit()

    # Repository rejects cross-user address binding before flushing.
    with pytest.raises(OwnershipIntegrityError):
        users.upsert_profile(
            user_id=alice.id,
            dietary_preference="veg",
            default_address_id=bob_addr.id,
        )

    # Composite FK blocks direct SQL bypassing the repository.
    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE user_profiles SET default_address_id = :addr WHERE id = :pid"),
            {"addr": bob_addr.id.hex, "pid": alice_profile.id.hex},
        )
        db_session.flush()
    db_session.rollback()

    # Safe deletion clears own default_address_id and removes address cleanly.
    bob_profile = users.upsert_profile(user_id=bob.id, default_address_id=bob_addr.id)
    assert bob_profile.default_address_id == bob_addr.id
    assert users.delete_address_for_user(user_id=alice.id, address_id=bob_addr.id) is False
    assert users.delete_address_for_user(user_id=bob.id, address_id=bob_addr.id) is True
    db_session.refresh(bob_profile)
    assert bob_profile.default_address_id is None


def test_cross_user_cart_confirmation_blocked_in_repo_and_db(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)

    alice = users.create(name="Alice", email="alice-c@example.com", password_hash="hash-a")
    bob = users.create(name="Bob", email="bob-c@example.com", password_hash="hash-b")
    _seed_restaurant_and_dish(db_session)
    alice_cart = carts.create_cart(user_id=alice.id, restaurant_id="R001")
    now = utc_now()
    token_hash = hashlib.sha256(b"cross-user-cart-tok").hexdigest()
    db_session.commit()

    # Repository blocks confirming another user's cart.
    with pytest.raises(OwnershipIntegrityError):
        confs.create(
            confirmation_id="CNF-XUSER0001",
            user_id=bob.id,
            cart_id=alice_cart.id,
            cart_version=alice_cart.version,
            token_hash=token_hash,
            snapshot_subtotal=Decimal("100.00"),
            snapshot_delivery_fee=Decimal("0.00"),
            snapshot_tax_amount=Decimal("0.00"),
            snapshot_total_amount=Decimal("100.00"),
            expires_at=now + timedelta(minutes=5),
        )

    # Composite FK blocks direct ORM/SQL insertion bypassing the repository.
    with pytest.raises(IntegrityError):
        db_session.add(
            OrderConfirmationModel(
                id="CNF-XUSER0002",
                user_id=bob.id,
                cart_id=alice_cart.id,
                cart_version=alice_cart.version,
                token_hash=hashlib.sha256(b"direct-bad-cart").hexdigest(),
                snapshot_subtotal=Decimal("100.00"),
                snapshot_delivery_fee=Decimal("0.00"),
                snapshot_tax_amount=Decimal("0.00"),
                snapshot_total_amount=Decimal("100.00"),
                expires_at=now + timedelta(minutes=5),
            )
        )
        db_session.flush()
    db_session.rollback()

    # Stale cart version rejected at confirmation creation time too.
    with pytest.raises(ValueError, match="Stale cart version"):
        confs.create(
            confirmation_id="CNF-STALE0001",
            user_id=alice.id,
            cart_id=alice_cart.id,
            cart_version=alice_cart.version + 99,
            token_hash=hashlib.sha256(b"stale-ver-tok").hexdigest(),
            snapshot_subtotal=Decimal("100.00"),
            snapshot_delivery_fee=Decimal("0.00"),
            snapshot_tax_amount=Decimal("0.00"),
            snapshot_total_amount=Decimal("100.00"),
            expires_at=now + timedelta(minutes=5),
        )


def test_cross_user_order_confirmation_blocked_in_repo_and_db(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)
    orders = OrderRepository(db_session)

    alice = users.create(name="Alice", email="alice-o@example.com", password_hash="hash-a")
    bob = users.create(name="Bob", email="bob-o@example.com", password_hash="hash-b")
    _, dish = _seed_restaurant_and_dish(db_session, price="150.00")
    alice_cart = carts.create_cart(user_id=alice.id, restaurant_id="R001")
    carts.add_or_increment_item(cart=alice_cart, dish=dish, quantity=1)
    now = utc_now()
    confs.create(
        confirmation_id="CNF-ALICE0001",
        user_id=alice.id,
        cart_id=alice_cart.id,
        cart_version=alice_cart.version,
        token_hash=hashlib.sha256(b"alice-order-conf").hexdigest(),
        snapshot_subtotal=Decimal("150.00"),
        snapshot_delivery_fee=Decimal("0.00"),
        snapshot_tax_amount=Decimal("0.00"),
        snapshot_total_amount=Decimal("150.00"),
        expires_at=now + timedelta(minutes=10),
    )
    db_session.commit()

    def _build_bob_order(order_id: str) -> OrderModel:
        return OrderModel(
            id=order_id,
            user_id=bob.id,
            restaurant_id="R001",
            confirmation_id="CNF-ALICE0001",
            status="PLACED",
            subtotal=Decimal("150.00"),
            delivery_fee=Decimal("0.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("150.00"),
            delivery_line1="10 MG Rd",
            delivery_city="Bengaluru",
            delivery_state="Karnataka",
            delivery_pincode="560001",
        )

    bob_item = OrderItemModel(
        dish_id=dish.id,
        dish_name=dish.name,
        quantity=1,
        unit_price=Decimal("150.00"),
        item_subtotal=Decimal("150.00"),
    )

    # Repository rejects cross-user confirmation association.
    with pytest.raises(OwnershipIntegrityError):
        orders.create(order=_build_bob_order("ORD-BOB-BAD-1"), items=[bob_item])

    # Composite FK blocks direct ORM/SQL insert bypassing the repository.
    with pytest.raises(IntegrityError):
        db_session.add(_build_bob_order("ORD-BOB-BAD-2"))
        db_session.flush()
    db_session.rollback()


def test_cross_restaurant_cart_item_blocked_by_db_and_inactive_cart_blocked(
    db_session: Session,
) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    user = users.create(name="Kiran", email="kiran@example.com", password_hash="hash-k")
    _, dish1 = _seed_restaurant_and_dish(db_session, rid="R001", did="D0001", price="100.00")
    _, dish2 = _seed_restaurant_and_dish(db_session, rid="R002", did="D0026", price="200.00")
    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    db_session.commit()

    # Direct DB insert with cart's restaurant_id + dish from R002 fails dish composite FK.
    with pytest.raises(IntegrityError):
        db_session.add(
            CartItemModel(
                cart_id=cart.id,
                dish_id=dish2.id,
                restaurant_id="R001",
                quantity=1,
                unit_price=Decimal("200.00"),
                item_subtotal=Decimal("200.00"),
            )
        )
        db_session.flush()
    db_session.rollback()

    # Direct DB insert with dish's restaurant_id (R002) fails cart composite FK.
    with pytest.raises(IntegrityError):
        db_session.add(
            CartItemModel(
                cart_id=cart.id,
                dish_id=dish2.id,
                restaurant_id="R002",
                quantity=1,
                unit_price=Decimal("200.00"),
                item_subtotal=Decimal("200.00"),
            )
        )
        db_session.flush()
    db_session.rollback()

    # Non-ACTIVE cart cannot be mutated through the repository.
    cart.status = "CONVERTED"
    db_session.commit()
    with pytest.raises(CartNotActiveError):
        carts.add_or_increment_item(cart=cart, dish=dish1, quantity=1)
    with pytest.raises(CartNotActiveError):
        carts.update_item_quantity(cart=cart, dish_id=dish1.id, quantity=2)
    with pytest.raises(CartNotActiveError):
        carts.remove_item(cart=cart, dish_id=dish1.id)


def test_concurrent_confirmation_consumption_only_one_wins(tmp_path: Path) -> None:
    """Two concurrent sessions racing on the same confirmation allow only one winner."""
    db_url = f"sqlite:///{(tmp_path / 'conc.db').as_posix()}"
    command.upgrade(_build_alembic_config(db_url), "head")

    engine = create_db_engine(db_url)
    # Use a short busy timeout so SQLite serializes concurrent writers cleanly.
    factory = create_session_factory(engine)
    now = utc_now()
    token_hash = hashlib.sha256(b"race-token-secret").hexdigest()

    try:
        with factory() as setup:
            users = UserRepository(setup)
            carts = CartRepository(setup)
            confs = OrderConfirmationRepository(setup)
            user = users.create(name="Race", email="race@example.com", password_hash="hash-r")
            _seed_restaurant_and_dish(setup)
            cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
            confs.create(
                confirmation_id="CNF-RACE00001",
                user_id=user.id,
                cart_id=cart.id,
                cart_version=cart.version,
                token_hash=token_hash,
                snapshot_subtotal=Decimal("100.00"),
                snapshot_delivery_fee=Decimal("0.00"),
                snapshot_tax_amount=Decimal("0.00"),
                snapshot_total_amount=Decimal("100.00"),
                expires_at=now + timedelta(minutes=10),
            )
            setup.commit()
            user_id, cart_id, cart_version = user.id, cart.id, cart.version

        barrier = threading.Barrier(2)
        results: list[bool] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def _attempt() -> None:
            try:
                with factory() as s:
                    s.execute(text("PRAGMA busy_timeout=5000"))
                    barrier.wait(timeout=5)
                    won = OrderConfirmationRepository(s).consume_atomically(
                        confirmation_id="CNF-RACE00001",
                        user_id=user_id,
                        cart_id=cart_id,
                        cart_version=cart_version,
                        token_hash=token_hash,
                        now=now,
                    )
                    s.commit()
                    with lock:
                        results.append(won)
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                with lock:
                    errors.append(exc)

        t1 = threading.Thread(target=_attempt)
        t2 = threading.Thread(target=_attempt)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert not errors, f"Unexpected thread errors: {errors}"
        assert sorted(results) == [False, True]
    finally:
        engine.dispose()


def test_order_delivery_lifecycle_sync_and_transitions(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)
    orders = OrderRepository(db_session)
    deliveries = DeliveryRepository(db_session)

    user = users.create(name="Tara", email="tara@example.com", password_hash="hash-t")
    _, dish = _seed_restaurant_and_dish(db_session, price="120.00")
    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    carts.add_or_increment_item(cart=cart, dish=dish, quantity=1)
    now = utc_now()
    confs.create(
        confirmation_id="CNF-LIFE00001",
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=hashlib.sha256(b"life-token").hexdigest(),
        snapshot_subtotal=Decimal("120.00"),
        snapshot_delivery_fee=Decimal("0.00"),
        snapshot_tax_amount=Decimal("0.00"),
        snapshot_total_amount=Decimal("120.00"),
        expires_at=now + timedelta(minutes=10),
    )
    order = OrderModel(
        id="ORD-LIFE-01",
        user_id=user.id,
        restaurant_id="R001",
        confirmation_id="CNF-LIFE00001",
        status="PLACED",
        subtotal=Decimal("120.00"),
        delivery_fee=Decimal("0.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("120.00"),
        delivery_line1="1 Main Rd",
        delivery_city="Bengaluru",
        delivery_state="Karnataka",
        delivery_pincode="560001",
    )
    orders.create(
        order=order,
        items=[
            OrderItemModel(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=1,
                unit_price=Decimal("120.00"),
                item_subtotal=Decimal("120.00"),
            )
        ],
    )
    # Repository blocks creating delivery with mismatched initial status.
    with pytest.raises(ValueError, match="must match authoritative"):
        deliveries.create(DeliveryModel(order_id=order.id, status="ACCEPTED"))

    # DB composite FK also blocks mismatched delivery insert directly.
    with pytest.raises(IntegrityError):
        db_session.add(DeliveryModel(order_id=order.id, status="PREPARING"))
        db_session.flush()
    db_session.rollback()

    # Re-create matching delivery after rollback of previous uncommitted order flush.
    user = users.get_by_email("tara@example.com")
    assert user is None  # prior uncommitted setup rolled back; re-run clean committed setup
    user = users.create(name="Tara", email="tara@example.com", password_hash="hash-t")
    _, dish = _seed_restaurant_and_dish(db_session, price="120.00")
    cart = carts.create_cart(user_id=user.id, restaurant_id="R001")
    carts.add_or_increment_item(cart=cart, dish=dish, quantity=1)
    confs.create(
        confirmation_id="CNF-LIFE00001",
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=hashlib.sha256(b"life-token").hexdigest(),
        snapshot_subtotal=Decimal("120.00"),
        snapshot_delivery_fee=Decimal("0.00"),
        snapshot_tax_amount=Decimal("0.00"),
        snapshot_total_amount=Decimal("120.00"),
        expires_at=now + timedelta(minutes=10),
    )
    order = OrderModel(
        id="ORD-LIFE-01",
        user_id=user.id,
        restaurant_id="R001",
        confirmation_id="CNF-LIFE00001",
        status="PLACED",
        subtotal=Decimal("120.00"),
        delivery_fee=Decimal("0.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("120.00"),
        delivery_line1="1 Main Rd",
        delivery_city="Bengaluru",
        delivery_state="Karnataka",
        delivery_pincode="560001",
    )
    orders.create(
        order=order,
        items=[
            OrderItemModel(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=1,
                unit_price=Decimal("120.00"),
                item_subtotal=Decimal("120.00"),
            )
        ],
    )
    deliveries.create(DeliveryModel(order_id=order.id, status="PLACED"))
    db_session.commit()

    # Direct drift of deliveries.status away from orders.status rejected by composite FK.
    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE deliveries SET status = 'DELIVERED' WHERE order_id = :oid"),
            {"oid": order.id},
        )
        db_session.flush()
    db_session.rollback()

    # Illegal transition and non-cancelled cancellation_reason rejected.
    with pytest.raises(InvalidOrderTransitionError):
        transition_order_status(
            db_session,
            order_id=order.id,
            user_id=user.id,
            target_status="DELIVERED",
        )
    with pytest.raises(InvalidOrderTransitionError):
        transition_order_status(
            db_session,
            order_id=order.id,
            user_id=user.id,
            target_status="ACCEPTED",
            cancellation_reason="mistake",
        )

    # Legal forward transitions keep orders.status and deliveries.status strictly synced.
    for step_idx, status in enumerate(
        ("ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"),
        start=1,
    ):
        updated = transition_order_status(
            db_session,
            order_id=order.id,
            user_id=user.id,
            target_status=status,
            now=now + timedelta(minutes=step_idx * 5),
        )
        db_session.commit()
        assert updated.status == status
        assert updated.delivery is not None
        assert updated.delivery.status == status

    assert updated.delivery.accepted_at is not None
    assert updated.delivery.preparing_at is not None
    assert updated.delivery.out_for_delivery_at is not None
    assert updated.delivery.delivered_at is not None

    # Terminal state cannot regress.
    with pytest.raises(InvalidOrderTransitionError):
        transition_order_status(
            db_session,
            order_id=order.id,
            user_id=user.id,
            target_status="CANCELLED",
            cancellation_reason="too late",
        )


def test_historical_order_snapshot_and_user_deletion_retention(db_session: Session) -> None:
    users = UserRepository(db_session)
    carts = CartRepository(db_session)
    confs = OrderConfirmationRepository(db_session)
    orders = OrderRepository(db_session)

    # User without orders/confirmations can be deleted cleanly (cascades profile/address/cart).
    ephemeral = users.create(name="Temp", email="temp@example.com", password_hash="hash-temp")
    users.add_address(
        user_id=ephemeral.id,
        line1="5 Temp St",
        city="Pune",
        state="Maharashtra",
        pincode="411001",
    )
    db_session.commit()
    db_session.delete(ephemeral)
    db_session.commit()
    assert users.get_by_email("temp@example.com") is None

    # User with order history cannot be deleted (ON DELETE RESTRICT preserves history).
    buyer = users.create(name="Buyer", email="buyer@example.com", password_hash="hash-b")
    addr = users.add_address(
        user_id=buyer.id,
        line1="12 Old Lane",
        city="Bengaluru",
        state="Karnataka",
        pincode="560001",
    )
    _, dish = _seed_restaurant_and_dish(db_session, rid="R001", did="D0001", price="225.00")
    cart = carts.create_cart(user_id=buyer.id, restaurant_id="R001")
    carts.add_or_increment_item(cart=cart, dish=dish, quantity=2)
    confs.create(
        confirmation_id="CNF-HIST00001",
        user_id=buyer.id,
        cart_id=cart.id,
        cart_version=cart.version,
        token_hash=hashlib.sha256(b"hist-token").hexdigest(),
        snapshot_subtotal=Decimal("450.00"),
        snapshot_delivery_fee=Decimal("30.00"),
        snapshot_tax_amount=Decimal("22.50"),
        snapshot_total_amount=Decimal("502.50"),
        expires_at=utc_now() + timedelta(minutes=10),
    )
    order = OrderModel(
        id="ORD-HIST-01",
        user_id=buyer.id,
        restaurant_id="R001",
        confirmation_id="CNF-HIST00001",
        status="PLACED",
        subtotal=Decimal("450.00"),
        delivery_fee=Decimal("30.00"),
        tax_amount=Decimal("22.50"),
        total_amount=Decimal("502.50"),
        delivery_line1=addr.line1,
        delivery_city=addr.city,
        delivery_state=addr.state,
        delivery_pincode=addr.pincode,
    )
    orders.create(
        order=order,
        items=[
            OrderItemModel(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=2,
                unit_price=Decimal("225.00"),
                item_subtotal=Decimal("450.00"),
            )
        ],
    )
    db_session.commit()

    # Modifying saved address must not alter historical order delivery snapshot.
    addr.line1 = "999 New Address"
    db_session.commit()
    fetched = orders.get_by_id_for_user(user_id=buyer.id, order_id=order.id)
    assert fetched is not None
    assert fetched.delivery_line1 == "12 Old Lane"

    # Removing cart item allows deleting dish; order_items snapshot keeps NULL dish_id.
    carts.remove_item(cart=cart, dish_id=dish.id)
    db_session.commit()
    db_session.delete(dish)
    db_session.commit()
    db_session.expire_all()

    preserved = orders.get_by_id_for_user(user_id=buyer.id, order_id=order.id)
    assert preserved is not None
    assert preserved.items[0].dish_id is None
    assert preserved.items[0].dish_name == "Masala Dosa"
    assert preserved.items[0].unit_price == Decimal("225.00")
    assert preserved.items[0].item_subtotal == Decimal("450.00")

    # Deleting buyer with historical order is blocked by RESTRICT.
    with pytest.raises(IntegrityError):
        db_session.execute(
            text("DELETE FROM users WHERE id = :uid"),
            {"uid": buyer.id.hex},
        )
        db_session.flush()
    db_session.rollback()
    assert db_session.get(UserModel, buyer.id) is not None


def test_migration_0002_backfills_existing_cart_item_restaurant(tmp_path: Path) -> None:
    """Upgrading from 0001 -> 0002 backfills cart_items.restaurant_id cleanly."""
    db_url = f"sqlite:///{(tmp_path / 'backfill.db').as_posix()}"
    cfg = _build_alembic_config(db_url)
    command.upgrade(cfg, "0001_initial_schema")

    engine = create_db_engine(db_url)
    uid = uuid.uuid4().hex
    cid = uuid.uuid4().hex
    ciid = uuid.uuid4().hex
    now_iso = utc_now().isoformat()
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, is_active, "
                    "created_at, updated_at) VALUES (:id, 'B', 'b@example.com', 'h', 1, :t, :t)"
                ),
                {"id": uid, "t": now_iso},
            )
            conn.execute(
                text(
                    "INSERT INTO restaurants (id, name, city, cuisine, description, lat, lng, "
                    "rating, open_hours, is_open, price_band, created_at, updated_at) "
                    "VALUES ('R001', 'R', 'BLR', 'SI', 'D', 12.9, 77.5, 4.5, '10:00-22:00', "
                    "1, 2, :t, :t)"
                ),
                {"t": now_iso},
            )
            conn.execute(
                text(
                    "INSERT INTO dishes (id, restaurant_id, name, veg_type, jain_friendly, "
                    "spice_level, allergens, price, prep_minutes, rating, created_at, updated_at) "
                    "VALUES ('D0001', 'R001', 'Idli', 'veg', 1, 0, '[]', 100.00, 10, 4.5, :t, :t)"
                ),
                {"t": now_iso},
            )
            conn.execute(
                text(
                    "INSERT INTO carts (id, user_id, restaurant_id, status, version, "
                    "created_at, updated_at) VALUES (:cid, :uid, 'R001', 'ACTIVE', 1, :t, :t)"
                ),
                {"cid": cid, "uid": uid, "t": now_iso},
            )
            conn.execute(
                text(
                    "INSERT INTO cart_items (id, cart_id, dish_id, quantity, unit_price, "
                    "item_subtotal, created_at, updated_at) "
                    "VALUES (:ciid, :cid, 'D0001', 1, 100.00, 100.00, :t, :t)"
                ),
                {"ciid": ciid, "cid": cid, "t": now_iso},
            )

        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT restaurant_id FROM cart_items WHERE id = :ciid"),
                {"ciid": ciid},
            ).scalar_one()
        assert row == "R001"
    finally:
        engine.dispose()
