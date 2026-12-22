"""Tests for the restaurant menu service, dietary/allergen safety, and search/sorting."""

from __future__ import annotations

import json
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, literal, not_, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings
from app.db.models import DishModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory, get_db_session
from app.main import create_app
from app.repositories import DishRepository, RestaurantRepository
from app.schemas import DishSource, RestaurantSource

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_EXTRACTED_DIR = _REPO_ROOT / "data" / "extracted" / "twiggy_genie_v1"


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def menu_env(tmp_path: Path):
    db_url = f"sqlite:///{(tmp_path / 'menu_test.db').as_posix()}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    app = create_app(Settings(app_env="test"))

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


def _seed_menu(factory) -> None:
    r1 = RestaurantModel(
        id="R001",
        name="Spice Garden",
        city="Bengaluru",
        cuisine="South Indian",
        description="Fresh South Indian menu.",
        lat=12.97,
        lng=77.59,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    r2 = RestaurantModel(
        id="R002",
        name="Empty Kitchen",
        city="Pune",
        cuisine="Healthy",
        description="No dishes listed yet.",
        lat=18.52,
        lng=73.85,
        rating=4.0,
        open_hours="10:00-22:00",
        is_open=True,
        price_band=1,
    )
    r3 = RestaurantModel(
        id="R003",
        name="Other Restaurant",
        city="Mumbai",
        cuisine="Chinese",
        description="Different restaurant menu.",
        lat=19.07,
        lng=72.87,
        rating=4.2,
        open_hours="11:00-23:00",
        is_open=True,
        price_band=2,
    )
    dishes = [
        DishModel(
            id="D0001",
            restaurant_id="R001",
            name="Plain Idli",
            veg_type="veg",
            jain_friendly=True,
            spice_level=0,
            allergens=["gluten"],
            price=Decimal("100.00"),
            prep_minutes=10,
            rating=4.6,
        ),
        DishModel(
            id="D0002",
            restaurant_id="R001",
            name="Paneer Masala 100%",
            veg_type="veg",
            jain_friendly=False,
            spice_level=3,
            allergens=["dairy"],
            price=Decimal("240.50"),
            prep_minutes=20,
            rating=4.6,
        ),
        DishModel(
            id="D0003",
            restaurant_id="R001",
            name="Egg Curry_Special",
            veg_type="egg",
            jain_friendly=False,
            spice_level=4,
            allergens=["egg", "soy"],
            price=Decimal("220.00"),
            prep_minutes=18,
            rating=4.1,
        ),
        DishModel(
            id="D0004",
            restaurant_id="R001",
            name="Chicken\\Roast",
            veg_type="nonveg",
            jain_friendly=False,
            spice_level=5,
            allergens=["peanut", "dairy"],
            price=Decimal("320.00"),
            prep_minutes=25,
            rating=4.8,
        ),
        DishModel(
            id="D0005",
            restaurant_id="R001",
            name="Mystery Soup",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            allergens=[],  # Unknown allergen declaration!
            price=Decimal("150.00"),
            prep_minutes=12,
            rating=3.8,
        ),
        # Legitimate duplicate dish name inside the same restaurant.
        DishModel(
            id="D0006",
            restaurant_id="R001",
            name="Plain Idli",
            veg_type="veg",
            jain_friendly=True,
            spice_level=0,
            allergens=["soy"],
            price=Decimal("120.00"),
            prep_minutes=10,
            rating=4.0,
        ),
        # Dish belonging to R003 must never leak into R001's menu.
        DishModel(
            id="D0007",
            restaurant_id="R003",
            name="Hakka Noodles",
            veg_type="veg",
            jain_friendly=False,
            spice_level=2,
            allergens=["gluten", "soy"],
            price=Decimal("180.00"),
            prep_minutes=15,
            rating=4.3,
        ),
    ]
    with factory() as session:
        session.add_all([r1, r2, r3, *dishes])
        session.commit()


# --- API & restaurant isolation tests ---


def test_menu_basic_404_empty_and_isolation(menu_env) -> None:
    client, factory = menu_env
    _seed_menu(factory)

    # Nonexistent restaurant -> 404.
    assert client.get("/api/restaurants/R999/menu").status_code == 404

    # Existing restaurant with no dishes -> 200 empty.
    empty = client.get("/api/restaurants/R002/menu")
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["pagination"]["total"] == 0
    assert empty.json()["pagination"]["total_pages"] == 0

    # R001 returns only its 6 dishes (never D0007 from R003), preserving duplicate names.
    res = client.get("/api/restaurants/R001/menu?page_size=20")
    assert res.status_code == 200
    body = res.json()
    ids = {d["id"] for d in body["items"]}
    assert ids == {"D0001", "D0002", "D0003", "D0004", "D0005", "D0006"}
    assert "D0007" not in ids
    idlis = [d for d in body["items"] if d["name"] == "Plain Idli"]
    assert len(idlis) == 2

    # Pagination boundaries and deterministic rating DESC, id ASC tie-breaking.
    p1 = client.get("/api/restaurants/R001/menu?page=1&page_size=2").json()
    assert [d["id"] for d in p1["items"]] == ["D0004", "D0001"]
    assert p1["pagination"] == {
        "page": 1,
        "page_size": 2,
        "total": 6,
        "total_pages": 3,
        "has_next": True,
        "has_previous": False,
    }
    p2 = client.get("/api/restaurants/R001/menu?page=2&page_size=2").json()
    assert [d["id"] for d in p2["items"]] == ["D0002", "D0003"]
    assert p2["pagination"]["has_next"] is True
    assert p2["pagination"]["has_previous"] is True


# --- Dietary & allergen safety tests ---


def test_dietary_filters_never_mix_classifications(menu_env) -> None:
    client, factory = menu_env
    _seed_menu(factory)

    veg = client.get("/api/restaurants/R001/menu?veg_type=veg").json()
    assert {d["id"] for d in veg["items"]} == {"D0001", "D0002", "D0005", "D0006"}
    assert all(d["veg_type"] == "veg" for d in veg["items"])

    egg = client.get("/api/restaurants/R001/menu?veg_type=egg").json()
    assert [d["id"] for d in egg["items"]] == ["D0003"]

    nonveg = client.get("/api/restaurants/R001/menu?veg_type=nonveg").json()
    assert [d["id"] for d in nonveg["items"]] == ["D0004"]

    jain = client.get("/api/restaurants/R001/menu?jain_friendly=true").json()
    assert {d["id"] for d in jain["items"]} == {"D0001", "D0005", "D0006"}


def test_allergen_safety_excludes_unknown_by_default_and_never_claims_free(menu_env) -> None:
    client, factory = menu_env
    _seed_menu(factory)

    # Without allergen filter: empty declaration (D0005) is explicitly marked `unknown`.
    unfiltered = client.get("/api/restaurants/R001/menu").json()
    by_id = {d["id"]: d for d in unfiltered["items"]}
    assert by_id["D0005"]["allergen_info_status"] == "unknown"
    assert "cannot confirm absence" in by_id["D0005"]["allergen_notice"].lower()
    assert by_id["D0001"]["allergen_info_status"] == "declared"
    assert "allergen-free" not in json.dumps(unfiltered).lower()
    assert "allergen-safe" not in json.dumps(unfiltered).lower()

    # Excluding dairy: excludes D0002, D0004 (declared dairy) AND D0005 (unknown []).
    no_dairy = client.get(
        "/api/restaurants/R001/menu",
        params={"exclude_allergens": ["dairy"]},
    )
    assert no_dairy.status_code == 200
    no_dairy_body = no_dairy.json()
    assert {d["id"] for d in no_dairy_body["items"]} == {"D0001", "D0003", "D0006"}
    assert "D0005" not in {d["id"] for d in no_dairy_body["items"]}
    for item in no_dairy_body["items"]:
        assert item["allergen_info_status"] == "declared"
        assert "no selected allergens listed" in item["allergen_notice"].lower()
    assert "allergen-free" not in no_dairy.text.lower()
    assert "allergen-safe" not in no_dairy.text.lower()

    # Excluding multiple allergens: dairy + soy -> leaves only D0001 (gluten).
    multi = client.get(
        "/api/restaurants/R001/menu",
        params=[("exclude_allergens", "dairy"), ("exclude_allergens", "soy")],
    ).json()
    assert [d["id"] for d in multi["items"]] == ["D0001"]
    assert multi["filters"]["exclude_allergens"] == ["dairy", "soy"]

    # Explicit opt-in includes unknown D0005, still clearly labeled `unknown`.
    with_unknown = client.get(
        "/api/restaurants/R001/menu",
        params=[
            ("exclude_allergens", "dairy"),
            ("include_unknown_allergens", "true"),
        ],
    ).json()
    assert {d["id"] for d in with_unknown["items"]} == {"D0001", "D0003", "D0005", "D0006"}
    d5 = next(d for d in with_unknown["items"] if d["id"] == "D0005")
    assert d5["allergen_info_status"] == "unknown"

    # Invalid allergen rejected with 422.
    bad = client.get("/api/restaurants/R001/menu?exclude_allergens=sesame")
    assert bad.status_code == 422


# --- Numeric filters, search, sorting, and validation ---


def test_spice_price_rating_filters_and_validation(menu_env) -> None:
    client, factory = menu_env
    _seed_menu(factory)

    # Spice level 0 is valid and returns both idlis.
    zero_spice = client.get("/api/restaurants/R001/menu?min_spice_level=0&max_spice_level=0").json()
    assert {d["id"] for d in zero_spice["items"]} == {"D0001", "D0006"}

    mid_spice = client.get("/api/restaurants/R001/menu?min_spice_level=2&max_spice_level=4").json()
    assert {d["id"] for d in mid_spice["items"]} == {"D0002", "D0003"}

    # Decimal-safe max_price and min_rating combined.
    combo = client.get(
        "/api/restaurants/R001/menu",
        params={"max_price": "150.00", "min_rating": 4.0},
    ).json()
    assert {d["id"] for d in combo["items"]} == {"D0001", "D0006"}

    # Invalid query params -> 422 (including booleans, out-of-range, >2 decimals, inverted spice).
    for url in (
        "/api/restaurants/R001/menu?min_spice_level=4&max_spice_level=2",
        "/api/restaurants/R001/menu?min_spice_level=-1",
        "/api/restaurants/R001/menu?max_spice_level=6",
        "/api/restaurants/R001/menu?min_spice_level=true",
        "/api/restaurants/R001/menu?max_price=0",
        "/api/restaurants/R001/menu?max_price=-10.00",
        "/api/restaurants/R001/menu?max_price=10.123",
        "/api/restaurants/R001/menu?max_price=true",
        "/api/restaurants/R001/menu?max_price=false",
        "/api/restaurants/R001/menu?max_price=NaN",
        "/api/restaurants/R001/menu?min_rating=5.5",
        "/api/restaurants/R001/menu?veg_type=vegan",
        "/api/restaurants/R001/menu?sort_by=invalid",
        "/api/restaurants/R001/menu?page=0",
        "/api/restaurants/R001/menu?page_size=101",
    ):
        assert client.get(url).status_code == 422, f"Expected 422 for {url}"


def test_search_wildcard_escaping_and_sorting(menu_env) -> None:
    client, factory = menu_env
    _seed_menu(factory)

    assert [
        d["id"]
        for d in client.get("/api/restaurants/R001/menu", params={"search": "100%"}).json()["items"]
    ] == ["D0002"]
    assert [
        d["id"]
        for d in client.get(
            "/api/restaurants/R001/menu", params={"search": "Curry_Special"}
        ).json()["items"]
    ] == ["D0003"]
    assert [
        d["id"]
        for d in client.get(
            "/api/restaurants/R001/menu", params={"search": "Chicken\\Roast"}
        ).json()["items"]
    ] == ["D0004"]

    # SQL injection attempt returns 0 dishes and leaves data intact.
    sqli = client.get("/api/restaurants/R001/menu", params={"search": "' OR 1=1 --"}).json()
    assert sqli["pagination"]["total"] == 0
    assert client.get("/api/restaurants/R001/menu").json()["pagination"]["total"] == 6

    # Sorting in both directions.
    by_price_asc = client.get("/api/restaurants/R001/menu?sort_by=price&sort_order=asc").json()
    assert by_price_asc["items"][0]["id"] == "D0001"
    by_price_desc = client.get("/api/restaurants/R001/menu?sort_by=price&sort_order=desc").json()
    assert by_price_desc["items"][0]["id"] == "D0004"
    by_spice_desc = client.get(
        "/api/restaurants/R001/menu?sort_by=spice_level&sort_order=desc"
    ).json()
    assert by_spice_desc["items"][0]["id"] == "D0004"
    by_name_asc = client.get("/api/restaurants/R001/menu?sort_by=name&sort_order=asc").json()
    assert by_name_asc["items"][0]["id"] == "D0004"


def test_postgres_jsonb_allergen_sql_compilation() -> None:
    """Verify PostgreSQL SQL compiles with jsonb_array_length and JSONB containment (@>)."""
    stmt = (
        select(DishModel)
        .where(func.jsonb_array_length(DishModel.allergens) > 0)
        .where(not_(DishModel.allergens.op("@>")(literal(["dairy"], type_=postgresql.JSONB()))))
    )
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "jsonb_array_length" in compiled
    assert "@>" in compiled
    assert "NOT LIKE" not in compiled


def test_real_dataset_3000_dishes_menu_filtering(menu_env) -> None:
    """Verify real 120 restaurants + 3,000 dishes preserve counts and unknown allergens."""
    client, factory = menu_env
    raw_r = json.loads((_EXTRACTED_DIR / "restaurants.json").read_text(encoding="utf-8"))
    raw_d = json.loads((_EXTRACTED_DIR / "dishes.json").read_text(encoding="utf-8"))
    r_sources = [RestaurantSource.model_validate(row) for row in raw_r]
    d_sources = [DishSource.model_validate(row) for row in raw_d]

    with factory() as session:
        RestaurantRepository(session).upsert_many(r_sources)
        DishRepository(session).upsert_many(d_sources)
        session.commit()

    # Every restaurant in v1 has 25 dishes; check R001 pagination & allergen status.
    full_r001 = client.get("/api/restaurants/R001/menu?page_size=100").json()
    assert full_r001["pagination"]["total"] == 25
    expected_unknown = sum(1 for d in raw_d if d["restaurant_id"] == "R001" and not d["allergens"])
    actual_unknown = sum(1 for d in full_r001["items"] if d["allergen_info_status"] == "unknown")
    assert actual_unknown == expected_unknown

    # Excluding dairy on R001 must never return any unknown or dairy-containing dish.
    filtered = client.get(
        "/api/restaurants/R001/menu",
        params={"exclude_allergens": ["dairy"], "page_size": 100},
    ).json()
    for dish in filtered["items"]:
        assert dish["allergen_info_status"] == "declared"
        assert "dairy" not in dish["allergens"]
