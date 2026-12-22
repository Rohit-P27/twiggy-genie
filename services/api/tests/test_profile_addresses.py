"""Tests for authenticated user profile and saved delivery address management."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.db.models import AddressModel, UserProfileModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_TEST_SECRET = "phase05-test-jwt-secret-key-at-least-32-chars!"
_PASSWORD = "Strong-Phase05-Password-123"


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def api_env(tmp_path: Path):
    """Isolated migrated SQLite database, FastAPI TestClient, and session factory."""
    db_url = f"sqlite:///{(tmp_path / 'profile_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)

    @event.listens_for(engine, "connect")
    def _set_busy_timeout(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    factory = create_session_factory(engine)
    settings = Settings(app_env="test", jwt_secret_key=SecretStr(_TEST_SECRET))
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
    try:
        with TestClient(app) as client:
            yield client, factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _register_and_auth(client: TestClient, *, name: str, email: str) -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": _PASSWORD},
    )
    assert resp.status_code == 201
    data = resp.json()
    return data["user"]["id"], {"Authorization": f"Bearer {data['access_token']}"}


def _address_payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "label": "Home",
        "recipient_name": "Asha Rao",
        "phone": "+91 9876543210",
        "line1": "12 MG Road",
        "line2": "Apt 4B",
        "landmark": "Near Metro",
        "city": "Bengaluru",
        "state": "Karnataka",
        "country": "India",
        "pincode": "560001",
        "lat": 12.9716,
        "lng": 77.5946,
        "is_default": False,
    }
    base.update(overrides)
    return base


# --- Profile tests ---


def test_profile_requires_authentication(api_env) -> None:
    client, _ = api_env
    assert client.get("/api/profile").status_code == 401
    assert client.put("/api/profile", json={"diet": "jain"}).status_code == 401


def test_profile_get_initializes_and_put_updates_incrementally(api_env) -> None:
    client, _ = api_env
    user_id, headers = _register_and_auth(client, name="Asha", email="asha@example.com")

    # First GET initializes default profile idempotently.
    first = client.get("/api/profile", headers=headers)
    assert first.status_code == 200
    body = first.json()
    assert body["user_id"] == user_id
    assert body["diet"] == "veg"
    assert body["allergens"] == []
    assert body["default_budget"] is None
    assert body["default_address_id"] is None
    assert "created_at" in body and "updated_at" in body

    # Repeating GET returns the same profile without duplicating rows.
    again = client.get("/api/profile", headers=headers)
    assert again.status_code == 200
    assert again.json()["created_at"] == body["created_at"]

    # Update diet only.
    r1 = client.put("/api/profile", headers=headers, json={"diet": "jain"})
    assert r1.status_code == 200
    assert r1.json()["diet"] == "jain"
    assert r1.json()["allergens"] == []

    # Update allergens only; diet is preserved.
    r2 = client.put("/api/profile", headers=headers, json={"allergens": ["dairy", "peanut"]})
    assert r2.status_code == 200
    assert r2.json()["diet"] == "jain"
    assert r2.json()["allergens"] == ["dairy", "peanut"]

    # Update default_budget only; diet and allergens are preserved.
    r3 = client.put("/api/profile", headers=headers, json={"default_budget": "450.50"})
    assert r3.status_code == 200
    assert r3.json()["diet"] == "jain"
    assert r3.json()["allergens"] == ["dairy", "peanut"]
    assert Decimal(str(r3.json()["default_budget"])) == Decimal("450.50")

    # Updating diet preserves allergens and default_budget.
    r4 = client.put("/api/profile", headers=headers, json={"diet": "eggetarian"})
    assert r4.status_code == 200
    assert r4.json()["diet"] == "eggetarian"
    assert r4.json()["allergens"] == ["dairy", "peanut"]
    assert Decimal(str(r4.json()["default_budget"])) == Decimal("450.50")


@pytest.mark.parametrize(
    "payload",
    [
        {"diet": "vegan"},
        {"diet": None},
        {"allergens": ["sesame"]},
        {"allergens": ["dairy", "dairy"]},
        {"allergens": None},
        {"default_budget": "0"},
        {"default_budget": 0},
        {"default_budget": "-10.00"},
        {"default_budget": True},
        {"default_budget": False},
        {"default_budget": "100.123"},
        {"default_budget": "not-a-number"},
        {"user_id": str(uuid.uuid4())},
    ],
)
def test_profile_rejects_invalid_fields(api_env, payload: dict[str, object]) -> None:
    client, _ = api_env
    _, headers = _register_and_auth(client, name="Asha", email="val@example.com")
    resp = client.put("/api/profile", headers=headers, json=payload)
    assert resp.status_code == 422


def test_profile_default_address_isolation_and_explicit_null(api_env) -> None:
    client, _ = api_env
    _, alice_headers = _register_and_auth(client, name="Alice", email="alice-p@example.com")
    _, bob_headers = _register_and_auth(client, name="Bob", email="bob-p@example.com")

    bob_addr = client.post("/api/addresses", headers=bob_headers, json=_address_payload())
    assert bob_addr.status_code == 201
    bob_addr_id = bob_addr.json()["id"]

    # Alice cannot assign Bob's address as her default (404 avoids leaking existence).
    bad = client.put(
        "/api/profile",
        headers=alice_headers,
        json={"default_address_id": bob_addr_id},
    )
    assert bad.status_code == 404

    alice_addr = client.post("/api/addresses", headers=alice_headers, json=_address_payload())
    assert alice_addr.status_code == 201
    alice_addr_id = alice_addr.json()["id"]

    ok = client.put(
        "/api/profile",
        headers=alice_headers,
        json={"default_address_id": alice_addr_id},
    )
    assert ok.status_code == 200
    assert ok.json()["default_address_id"] == alice_addr_id

    fetched_addr = client.get(f"/api/addresses/{alice_addr_id}", headers=alice_headers)
    assert fetched_addr.json()["is_default"] is True

    # Explicit null clears both profile.default_address_id and address.is_default.
    cleared = client.put("/api/profile", headers=alice_headers, json={"default_address_id": None})
    assert cleared.status_code == 200
    assert cleared.json()["default_address_id"] is None
    assert (
        client.get(f"/api/addresses/{alice_addr_id}", headers=alice_headers).json()["is_default"]
        is False
    )


# --- Address CRUD, ownership, validation, and concurrency tests ---


def test_address_crud_and_default_switching(api_env) -> None:
    client, _ = api_env
    _, headers = _register_and_auth(client, name="Raj", email="raj@example.com")

    # Unauthenticated rejected.
    assert client.get("/api/addresses").status_code == 401
    assert client.post("/api/addresses", json=_address_payload()).status_code == 401

    # Create two addresses; first is default.
    a1 = client.post(
        "/api/addresses",
        headers=headers,
        json=_address_payload(label="Home", is_default=True),
    )
    assert a1.status_code == 201
    a1_id = a1.json()["id"]
    assert a1.json()["is_default"] is True
    assert a1.json()["country"] == "India"
    assert client.get("/api/profile", headers=headers).json()["default_address_id"] == a1_id

    a2 = client.post(
        "/api/addresses",
        headers=headers,
        json=_address_payload(label="Work", line1="45 Indiranagar", is_default=False),
    )
    assert a2.status_code == 201
    a2_id = a2.json()["id"]

    # List returns both owned addresses (default first).
    listed = client.get("/api/addresses", headers=headers)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [a1_id, a2_id]

    # Retrieve single address.
    one = client.get(f"/api/addresses/{a2_id}", headers=headers)
    assert one.status_code == 200
    assert one.json()["label"] == "Work"

    # Update address preserves omitted fields.
    upd = client.put(f"/api/addresses/{a2_id}", headers=headers, json={"landmark": "Opposite Park"})
    assert upd.status_code == 200
    assert upd.json()["landmark"] == "Opposite Park"
    assert upd.json()["line1"] == "45 Indiranagar"

    # Switch default atomically via dedicated endpoint.
    switched = client.put(f"/api/addresses/{a2_id}/default", headers=headers)
    assert switched.status_code == 200
    assert switched.json()["is_default"] is True
    assert client.get(f"/api/addresses/{a1_id}", headers=headers).json()["is_default"] is False
    assert client.get("/api/profile", headers=headers).json()["default_address_id"] == a2_id

    # Delete default address clears profile.default_address_id and leaves DB valid.
    deleted = client.delete(f"/api/addresses/{a2_id}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/addresses/{a2_id}", headers=headers).status_code == 404
    assert client.get("/api/profile", headers=headers).json()["default_address_id"] is None


def test_cross_user_address_isolation(api_env) -> None:
    client, _ = api_env
    _, alice_headers = _register_and_auth(client, name="Alice", email="alice-a@example.com")
    _, bob_headers = _register_and_auth(client, name="Bob", email="bob-a@example.com")

    alice_addr = client.post(
        "/api/addresses",
        headers=alice_headers,
        json=_address_payload(label="Alice Home", is_default=True),
    )
    assert alice_addr.status_code == 201
    addr_id = alice_addr.json()["id"]

    # Bob's list never contains Alice's address.
    assert client.get("/api/addresses", headers=bob_headers).json() == []
    # Bob cannot read, update, delete, or set default on Alice's address.
    assert client.get(f"/api/addresses/{addr_id}", headers=bob_headers).status_code == 404
    assert (
        client.put(
            f"/api/addresses/{addr_id}",
            headers=bob_headers,
            json={"label": "Hacked"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/addresses/{addr_id}", headers=bob_headers).status_code == 404
    assert client.put(f"/api/addresses/{addr_id}/default", headers=bob_headers).status_code == 404

    # Alice's address remains untouched.
    check = client.get(f"/api/addresses/{addr_id}", headers=alice_headers)
    assert check.status_code == 200
    assert check.json()["label"] == "Alice Home"


@pytest.mark.parametrize(
    "overrides",
    [
        {"pincode": "012345"},
        {"pincode": "5600"},
        {"phone": "12345"},
        {"phone": "98765abcde"},
        {"line1": "   "},
        {"city": ""},
        {"country": "   "},
        {"lat": 12.9716, "lng": None},
        {"lat": None, "lng": 77.5946},
        {"lat": True, "lng": 77.5946},
        {"user_id": str(uuid.uuid4())},
    ],
)
def test_address_create_rejects_invalid_inputs(api_env, overrides: dict[str, object]) -> None:
    client, _ = api_env
    _, headers = _register_and_auth(client, name="Meera", email="meera-v@example.com")
    resp = client.post("/api/addresses", headers=headers, json=_address_payload(**overrides))
    assert resp.status_code == 422


def test_address_update_rejects_partial_coordinates_and_null_required_field(api_env) -> None:
    client, _ = api_env
    _, headers = _register_and_auth(client, name="Meera", email="meera-u@example.com")

    created = client.post(
        "/api/addresses",
        headers=headers,
        json=_address_payload(lat=None, lng=None),
    )
    assert created.status_code == 201
    addr_id = created.json()["id"]

    # Adding only lat without lng rejected.
    bad_coord = client.put(f"/api/addresses/{addr_id}", headers=headers, json={"lat": 12.97})
    assert bad_coord.status_code == 422

    # Explicit null on required non-nullable field rejected.
    bad_null = client.put(f"/api/addresses/{addr_id}", headers=headers, json={"city": None})
    assert bad_null.status_code == 422

    # Valid paired coordinates succeed.
    good = client.put(
        f"/api/addresses/{addr_id}",
        headers=headers,
        json={"lat": 12.97, "lng": 77.59},
    )
    assert good.status_code == 200
    assert good.json()["lat"] == 12.97
    assert good.json()["lng"] == 77.59


def test_concurrent_default_address_updates_leave_single_default(api_env) -> None:
    client, factory = api_env
    user_id, headers = _register_and_auth(client, name="Race", email="race-addr@example.com")

    a1 = client.post("/api/addresses", headers=headers, json=_address_payload(label="Home")).json()[
        "id"
    ]
    a2 = client.post("/api/addresses", headers=headers, json=_address_payload(label="Work")).json()[
        "id"
    ]

    barrier = threading.Barrier(2)
    statuses: list[int] = []
    lock = threading.Lock()

    def _set_default(addr_id: str) -> None:
        barrier.wait(timeout=5)
        resp = client.put(f"/api/addresses/{addr_id}/default", headers=headers)
        with lock:
            statuses.append(resp.status_code)

    t1 = threading.Thread(target=_set_default, args=(a1,))
    t2 = threading.Thread(target=_set_default, args=(a2,))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    # Every response is either 200 (winner/serialized) or 409 (conflict safely rolled back).
    assert all(code in {200, 409} for code in statuses)
    assert 200 in statuses

    with factory() as session:
        uid = uuid.UUID(user_id)
        defaults = list(
            session.scalars(
                select(AddressModel).where(
                    AddressModel.user_id == uid,
                    AddressModel.is_default.is_(True),
                )
            ).all()
        )
        profile = session.scalar(select(UserProfileModel).where(UserProfileModel.user_id == uid))
        assert len(defaults) == 1
        assert profile is not None
        assert profile.default_address_id == defaults[0].id


def test_migration_0003_adds_country_default_and_check(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'mig0003.db').as_posix()}"
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0002_integrity_hardening")

    engine = create_db_engine(db_url)
    uid = uuid.uuid4().hex
    aid = uuid.uuid4().hex
    now_iso = "2026-12-22T00:00:00+00:00"
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, is_active, "
                    "created_at, updated_at) VALUES (:id, 'A', 'a@example.com', 'h', 1, :t, :t)"
                ),
                {"id": uid, "t": now_iso},
            )
            conn.execute(
                text(
                    "INSERT INTO addresses (id, user_id, line1, city, state, pincode, "
                    "is_default, created_at, updated_at) "
                    "VALUES (:aid, :uid, '10 Rd', 'BLR', 'KA', '560001', 0, :t, :t)"
                ),
                {"aid": aid, "uid": uid, "t": now_iso},
            )

        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            country = conn.execute(
                text("SELECT country FROM addresses WHERE id = :aid"),
                {"aid": aid},
            ).scalar_one()
        assert country == "India"

        # Blank country rejected by CHECK constraint.
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text("UPDATE addresses SET country = '   ' WHERE id = :aid"),
                {"aid": aid},
            )
    finally:
        engine.dispose()
