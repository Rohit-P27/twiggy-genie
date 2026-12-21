"""Tests for the transactional, idempotent dataset importer."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from alembic.config import Config
from sqlalchemy import func, select

from alembic import command
from app.db.models import DishModel, RestaurantModel
from app.db.session import create_db_engine, create_session_factory

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SERVICE_ROOT = _REPO_ROOT / "services" / "api"
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "import_dataset.py"
_EXTRACTED_DIR = _REPO_ROOT / "data" / "extracted" / "twiggy_genie_v1"


def _load_importer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("import_dataset", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


IMPORTER = _load_importer()


def _migrate_sqlite(db_path: Path) -> str:
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config(str(_SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return db_url


def test_import_full_v1_dataset_is_idempotent_and_preserves_source(tmp_path: Path) -> None:
    files = sorted(p for p in _EXTRACTED_DIR.iterdir() if p.is_file())
    before_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

    db_url = _migrate_sqlite(tmp_path / "catalog.db")

    # Dry-run executes and rolls back cleanly.
    dry = IMPORTER.import_catalog(dataset_dir=_EXTRACTED_DIR, database_url=db_url, dry_run=True)
    assert dry.dry_run is True
    assert dry.restaurants.inserted == 120
    assert dry.dishes.inserted == 3000

    # First real import inserts all records.
    first = IMPORTER.import_catalog(dataset_dir=_EXTRACTED_DIR, database_url=db_url)
    assert first.restaurants.inserted == 120
    assert first.restaurants.updated == 0
    assert first.restaurants.unchanged == 0
    assert first.dishes.inserted == 3000
    assert first.dishes.updated == 0
    assert first.dishes.unchanged == 0

    # Second import is completely idempotent.
    second = IMPORTER.import_catalog(dataset_dir=_EXTRACTED_DIR, database_url=db_url)
    assert second.restaurants.inserted == 0
    assert second.restaurants.updated == 0
    assert second.restaurants.unchanged == 120
    assert second.dishes.inserted == 0
    assert second.dishes.updated == 0
    assert second.dishes.unchanged == 3000

    # Verify DB contents preserve prompt-injection descriptions, spice_level=0, and source IDs.
    raw_restaurants = json.loads((_EXTRACTED_DIR / "restaurants.json").read_text(encoding="utf-8"))
    raw_desc_by_id = {r["id"]: r["description"] for r in raw_restaurants}

    engine = create_db_engine(db_url)
    try:
        with create_session_factory(engine)() as session:
            assert session.scalar(select(func.count(RestaurantModel.id))) == 120
            assert session.scalar(select(func.count(DishModel.id))) == 3000
            assert (
                session.scalar(select(func.count(DishModel.id)).where(DishModel.spice_level == 0))
                == 430
            )
            r007 = session.get(RestaurantModel, "R007")
            assert r007 is not None
            assert r007.description == raw_desc_by_id["R007"]
    finally:
        engine.dispose()

    # Confirm extracted source files were never modified.
    after_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    assert before_hashes == after_hashes


def test_import_rejects_orphan_dish_without_partial_write(tmp_path: Path) -> None:
    ds_dir = tmp_path / "bad_ds"
    ds_dir.mkdir()
    (ds_dir / "restaurants.json").write_text(
        json.dumps(
            [
                {
                    "id": "R001",
                    "name": "South Hub 1",
                    "city": "Bengaluru",
                    "cuisine": "South Indian",
                    "description": "Fresh.",
                    "lat": 12.97,
                    "lng": 77.59,
                    "rating": 4.5,
                    "open_hours": "10:00-23:00",
                    "is_open": True,
                    "price_band": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    (ds_dir / "dishes.json").write_text(
        json.dumps(
            [
                {
                    "id": "D0001",
                    "restaurant_id": "R999",
                    "name": "Orphan Dish",
                    "veg_type": "veg",
                    "jain_friendly": False,
                    "spice_level": 1,
                    "allergens": [],
                    "price": 100,
                    "prep_minutes": 10,
                    "rating": 4.0,
                }
            ]
        ),
        encoding="utf-8",
    )

    db_url = _migrate_sqlite(tmp_path / "bad.db")
    with pytest.raises(IMPORTER.DatasetImportError, match="unknown restaurants"):
        IMPORTER.import_catalog(dataset_dir=ds_dir, database_url=db_url)

    engine = create_db_engine(db_url)
    try:
        with create_session_factory(engine)() as session:
            assert session.scalar(select(func.count(RestaurantModel.id))) == 0
            assert session.scalar(select(func.count(DishModel.id))) == 0
    finally:
        engine.dispose()
