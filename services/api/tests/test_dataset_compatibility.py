"""Compatibility tests validating real extracted dataset rows against Pydantic models."""

from __future__ import annotations

import json
from pathlib import Path

from app.domain import Dish, Restaurant
from app.schemas import DishSource, RestaurantSource

_REPO_ROOT = Path(__file__).resolve().parents[3]
_EXTRACTED_DIR = _REPO_ROOT / "data" / "extracted" / "twiggy_genie_v1"


def test_all_120_restaurants_validate_against_source_and_domain_models() -> None:
    raw = json.loads((_EXTRACTED_DIR / "restaurants.json").read_text(encoding="utf-8"))
    assert len(raw) == 120

    sources = [RestaurantSource.model_validate(item) for item in raw]
    entities = [Restaurant.model_validate(item) for item in raw]

    assert len(sources) == 120
    assert len(entities) == 120
    # Confirm untrusted prompt-injection descriptions remain intact and unaltered.
    assert [s.description for s in sources] == [item["description"] for item in raw]


def test_all_3000_dishes_validate_against_source_and_domain_models() -> None:
    raw = json.loads((_EXTRACTED_DIR / "dishes.json").read_text(encoding="utf-8"))
    assert len(raw) == 3000

    sources = [DishSource.model_validate(item) for item in raw]
    entities = [Dish.model_validate(item) for item in raw]

    assert len(sources) == 3000
    assert len(entities) == 3000
    assert sum(1 for dish in sources if dish.spice_level == 0) == 430
