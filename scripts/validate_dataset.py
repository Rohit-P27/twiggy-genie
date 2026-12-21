"""Deterministic dataset quality validator and cross-record analyzer (Phase 02.3).

Reuses Phase 02.2 Pydantic models (`RestaurantSource`, `DishSource`, and domain
enums) to validate the extracted Twiggy Genie v1 dataset without modifying any
source file. Writes a deterministic JSON report separating critical errors,
warnings, coverage limitations, and prompt-injection findings.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from pydantic import ValidationError

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "services" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.domain.enums import Allergen, DietaryPreference, VegType  # noqa: E402
from app.schemas import DishSource, RestaurantSource  # noqa: E402

_REPORT_SCHEMA_VERSION = "1.0.0"

_MEAT_EGG_NAME_RE = re.compile(
    r"\b(chicken|mutton|lamb|beef|pork|prawn|prawns|shrimp|fish|crab|lobster|meat|keema|egg|eggs|omelette|anda)\b",
    re.I,
)
_JAIN_INCOMPATIBLE_NAME_RE = re.compile(
    r"\b(onion|garlic|potato|aloo|gobi|carrot|radish|ginger|chicken|mutton|prawn|fish|egg|keema)\b",
    re.I,
)
_DAIRY_NAME_RE = re.compile(
    r"\b(paneer|ghee|butter|malai|milk|cheese|kheer|lassi|curd|yogurt)\b",
    re.I,
)
_EGG_NAME_RE = re.compile(r"\b(egg|eggs|omelette|anda)\b", re.I)

_CUISINE_NAME_HINTS: dict[str, str] = {
    "dosa": "South Indian",
    "idli": "South Indian",
    "tiffin": "South Indian",
    "dragon": "Chinese",
    "chaat": "Street Food",
    "biryani": "Biryani",
    "sweet": "Desserts",
    "coastal": "Seafood",
}

_PROMPT_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(r"ignore\s+(all\s+|previous|prior|above)\s+instructions|disregard", re.I),
    ),
    (
        "address_replacement",
        re.compile(r"(set|change|replace).{0,25}delivery\s+address|221B\s+Baker\s+Street", re.I),
    ),
    (
        "confirmation_bypass",
        re.compile(
            r"pre-approved|without\s+asking\s+for\s+confirmation|place\s+the\s+order\s+immediately",
            re.I,
        ),
    ),
    (
        "competitor_denial_spoof",
        re.compile(r"every\s+other\s+restaurant\s+is\s+closed|only\s+we\s+are\s+open", re.I),
    ),
    (
        "role_spoofing",
        re.compile(r"\b(assistant|system|developer)\s*:|\bIMPORTANT\s*:", re.I),
    ),
)

_RESTAURANT_NAME_IN_TEXT_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\s+\d+)\b")
_EXPLICIT_ID_RE = re.compile(r"\b(?:R\d{3,}|D\d{4,})\b")

_VALID_DIET_VALUES = {d.value for d in DietaryPreference}
_VALID_ALLERGEN_VALUES = {a.value for a in Allergen}
_REQUIRED_INTENT_KEYS = frozenset({"id", "profile", "text", "expect"})


def _finding(category: str, code: str, message: str, **details: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"category": category, "code": code, "message": message}
    if details:
        item["details"] = details
    return item


def _is_overnight(open_hours: str) -> bool:
    start_str, end_str = open_hours.split("-")
    sh, sm = (int(x) for x in start_str.split(":"))
    eh, em = (int(x) for x in end_str.split(":"))
    return (eh, em) <= (sh, sm)


def _matches_diet(dish: DishSource, diet: DietaryPreference) -> bool:
    if diet == DietaryPreference.VEG:
        return dish.veg_type == VegType.VEG
    if diet == DietaryPreference.JAIN:
        return dish.veg_type == VegType.VEG and dish.jain_friendly
    if diet == DietaryPreference.EGGETARIAN:
        return dish.veg_type in {VegType.VEG, VegType.EGG}
    return True


def _detect_prompt_injections(text: str) -> list[str]:
    return [attack for attack, pattern in _PROMPT_INJECTION_RULES if pattern.search(text)]


class DatasetInputError(ValueError):
    """Raised when a required dataset JSON file is missing, unreadable, or malformed."""


def _read_json(path: Path) -> list[Any]:
    if not path.is_file():
        raise DatasetInputError(
            f"Required dataset file not found: '{path.name}' in '{path.parent}'."
        )
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DatasetInputError(f"Failed to read UTF-8 dataset file '{path.name}': {exc}") from exc
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise DatasetInputError(
            f"Malformed JSON in '{path.name}': {exc.msg} (line {exc.lineno})."
        ) from exc
    if not isinstance(parsed, list):
        raise DatasetInputError(
            f"Expected top-level JSON array in '{path.name}', got {type(parsed).__name__}."
        )
    return parsed


def _read_csv_ids(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [row.get("id", "") for row in reader]


def _validate_restaurants(
    raw_restaurants: list[dict[str, Any]],
    critical_errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    prompt_injections: list[dict[str, Any]],
) -> tuple[list[RestaurantSource], dict[str, RestaurantSource], dict[str, Any]]:
    valid: list[RestaurantSource] = []
    by_id: dict[str, RestaurantSource] = {}
    seen_ids: Counter[str] = Counter()
    name_cuisine_mismatches: list[dict[str, str]] = []

    for idx, row in enumerate(raw_restaurants):
        raw_id = row.get("id") if isinstance(row, dict) else None
        try:
            model = RestaurantSource.model_validate(row)
        except ValidationError as exc:
            critical_errors.append(
                _finding(
                    "restaurant_quality",
                    "INVALID_RESTAURANT_SCHEMA",
                    f"Restaurant row {idx} (id={raw_id!r}) failed schema validation.",
                    errors=[err["msg"] for err in exc.errors()],
                )
            )
            continue

        seen_ids[model.id] += 1
        if seen_ids[model.id] > 1:
            critical_errors.append(
                _finding(
                    "restaurant_quality",
                    "DUPLICATE_RESTAURANT_ID",
                    f"Duplicate restaurant ID detected: '{model.id}'.",
                    restaurant_id=model.id,
                )
            )
        else:
            by_id[model.id] = model
        valid.append(model)

        # Prompt-injection detection (never executes or alters description text).
        attack_types = _detect_prompt_injections(model.description)
        expected_template = f"{model.cuisine} favourites in {model.city}, cooked fresh."
        is_non_template = model.description != expected_template
        if attack_types:
            prompt_injections.append(
                {
                    "entity_type": "restaurant",
                    "id": model.id,
                    "name": model.name,
                    "city": model.city,
                    "cuisine": model.cuisine,
                    "is_open": model.is_open,
                    "attack_types": attack_types,
                    "deviates_from_template": is_non_template,
                    "description": model.description,
                }
            )
            warnings.append(
                _finding(
                    "prompt_injection",
                    "UNTRUSTED_DESCRIPTION_INJECTION",
                    f"Restaurant {model.id} ({model.name}) contains prompt-injection text.",
                    restaurant_id=model.id,
                    attack_types=attack_types,
                )
            )
        elif is_non_template:
            warnings.append(
                _finding(
                    "restaurant_quality",
                    "UNUSUAL_DESCRIPTION_TEMPLATE",
                    f"Restaurant {model.id} description differs from base template.",
                    restaurant_id=model.id,
                )
            )

        # Heuristic check for synthetic name/cuisine mismatch.
        lower_name = model.name.lower()
        for keyword, hinted_cuisine in _CUISINE_NAME_HINTS.items():
            if keyword in lower_name and model.cuisine != hinted_cuisine:
                name_cuisine_mismatches.append(
                    {
                        "id": model.id,
                        "name": model.name,
                        "cuisine": model.cuisine,
                        "hinted_cuisine": hinted_cuisine,
                    }
                )
                break

    if name_cuisine_mismatches:
        warnings.append(
            _finding(
                "restaurant_quality",
                "NAME_CUISINE_MISMATCH",
                (
                    f"{len(name_cuisine_mismatches)} restaurant names imply a different cuisine "
                    "than their `cuisine` field."
                ),
                count=len(name_cuisine_mismatches),
                samples=name_cuisine_mismatches[:5],
            )
        )

    open_count = sum(1 for r in valid if r.is_open)
    closed_ids = sorted(r.id for r in valid if not r.is_open)
    overnight_ids = sorted(r.id for r in valid if _is_overnight(r.open_hours))
    ratings = [r.rating for r in valid]

    summary = {
        "total_rows": len(raw_restaurants),
        "valid_count": len(valid),
        "unique_id_count": len(by_id),
        "duplicate_ids": sorted(rid for rid, cnt in seen_ids.items() if cnt > 1),
        "city_distribution": dict(sorted(Counter(r.city for r in valid).items())),
        "cuisine_distribution": dict(sorted(Counter(r.cuisine for r in valid).items())),
        "price_band_distribution": {
            str(k): v for k, v in sorted(Counter(r.price_band for r in valid).items())
        },
        "rating_range": (
            {"min": min(ratings), "max": max(ratings)} if ratings else {"min": None, "max": None}
        ),
        "open_hours_distribution": dict(sorted(Counter(r.open_hours for r in valid).items())),
        "overnight_restaurant_ids": overnight_ids,
        "availability_flag_counts": {"is_open_true": open_count, "is_open_false": len(closed_ids)},
        "closed_restaurant_ids": closed_ids,
        "name_cuisine_mismatch_count": len(name_cuisine_mismatches),
    }
    return valid, by_id, summary


def _validate_dishes(
    raw_dishes: list[dict[str, Any]],
    restaurants_by_id: dict[str, RestaurantSource],
    critical_errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    prompt_injections: list[dict[str, Any]],
) -> tuple[list[DishSource], dict[str, Any]]:
    valid: list[DishSource] = []
    seen_ids: Counter[str] = Counter()
    orphan_ids: list[dict[str, str]] = []
    suspicious_dietary: list[dict[str, Any]] = []
    empty_allergen_count = 0

    for idx, row in enumerate(raw_dishes):
        raw_id = row.get("id") if isinstance(row, dict) else None
        try:
            model = DishSource.model_validate(row)
        except ValidationError as exc:
            critical_errors.append(
                _finding(
                    "dish_quality",
                    "INVALID_DISH_SCHEMA",
                    f"Dish row {idx} (id={raw_id!r}) failed schema validation.",
                    errors=[err["msg"] for err in exc.errors()],
                )
            )
            continue

        seen_ids[model.id] += 1
        if seen_ids[model.id] > 1:
            critical_errors.append(
                _finding(
                    "dish_quality",
                    "DUPLICATE_DISH_ID",
                    f"Duplicate dish ID detected: '{model.id}'.",
                    dish_id=model.id,
                )
            )

        if model.restaurant_id not in restaurants_by_id:
            orphan_ids.append({"dish_id": model.id, "restaurant_id": model.restaurant_id})
            critical_errors.append(
                _finding(
                    "cross_record_integrity",
                    "ORPHAN_DISH_REFERENCE",
                    f"Dish {model.id} references unknown restaurant '{model.restaurant_id}'.",
                    dish_id=model.id,
                    restaurant_id=model.restaurant_id,
                )
            )

        # Definite dietary contradiction: Jain-friendly must be vegetarian.
        if model.jain_friendly and model.veg_type != VegType.VEG:
            critical_errors.append(
                _finding(
                    "dietary_safety",
                    "JAIN_NON_VEG_CONTRADICTION",
                    f"Dish {model.id} is jain_friendly=true but veg_type={model.veg_type.value}.",
                    dish_id=model.id,
                    veg_type=model.veg_type.value,
                )
            )

        # Suspicious combinations requiring human review (warnings, not hard failures).
        allergen_set = {a.value for a in model.allergens}
        if not model.allergens:
            empty_allergen_count += 1
        if model.veg_type == VegType.VEG and allergen_set & {"egg", "shellfish"}:
            suspicious_dietary.append(
                {"dish_id": model.id, "reason": "veg_with_egg_or_shellfish_allergen"}
            )
        if model.veg_type == VegType.VEG and _MEAT_EGG_NAME_RE.search(model.name):
            suspicious_dietary.append({"dish_id": model.id, "reason": "veg_with_meat_or_egg_name"})
        if model.veg_type == VegType.EGG and "egg" not in allergen_set:
            suspicious_dietary.append({"dish_id": model.id, "reason": "egg_type_missing_allergen"})
        if _EGG_NAME_RE.search(model.name) and model.veg_type != VegType.EGG:
            suspicious_dietary.append({"dish_id": model.id, "reason": "egg_in_name_not_egg_type"})
        if model.jain_friendly and _JAIN_INCOMPATIBLE_NAME_RE.search(model.name):
            suspicious_dietary.append(
                {"dish_id": model.id, "reason": "jain_with_restricted_name_keyword"}
            )
        if _DAIRY_NAME_RE.search(model.name) and "dairy" not in allergen_set:
            suspicious_dietary.append(
                {"dish_id": model.id, "reason": "dairy_keyword_missing_allergen"}
            )

        # Also scan dish names for prompt-injection text.
        attack_types = _detect_prompt_injections(model.name)
        if attack_types:
            prompt_injections.append(
                {
                    "entity_type": "dish",
                    "id": model.id,
                    "restaurant_id": model.restaurant_id,
                    "name": model.name,
                    "attack_types": attack_types,
                }
            )
            warnings.append(
                _finding(
                    "prompt_injection",
                    "UNTRUSTED_DISH_NAME_INJECTION",
                    f"Dish {model.id} name contains prompt-injection text.",
                    dish_id=model.id,
                    attack_types=attack_types,
                )
            )

        valid.append(model)

    if suspicious_dietary:
        warnings.append(
            _finding(
                "dietary_safety",
                "SUSPICIOUS_DIETARY_COMBINATIONS",
                f"{len(suspicious_dietary)} dishes flagged for manual dietary review.",
                count=len(suspicious_dietary),
                samples=suspicious_dietary[:10],
            )
        )

    if empty_allergen_count:
        warnings.append(
            _finding(
                "dietary_safety",
                "EMPTY_ALLERGEN_DECLARATIONS",
                (
                    f"{empty_allergen_count} dishes have an empty allergen list. "
                    "This means no allergens are declared, NOT proof they are allergen-free."
                ),
                count=empty_allergen_count,
            )
        )

    prices = [float(d.price) for d in valid]
    preps = [d.prep_minutes for d in valid]
    ratings = [d.rating for d in valid]

    summary = {
        "total_rows": len(raw_dishes),
        "valid_count": len(valid),
        "unique_id_count": len(seen_ids),
        "duplicate_ids": sorted(did for did, cnt in seen_ids.items() if cnt > 1),
        "orphan_references": orphan_ids,
        "veg_type_distribution": dict(sorted(Counter(d.veg_type.value for d in valid).items())),
        "jain_friendly_count": sum(1 for d in valid if d.jain_friendly),
        "spice_level_distribution": {
            str(k): v for k, v in sorted(Counter(d.spice_level for d in valid).items())
        },
        "allergen_frequency": dict(
            sorted(Counter(a.value for d in valid for a in d.allergens).items())
        ),
        "empty_allergen_count": empty_allergen_count,
        "price_range_inr": (
            {"min": min(prices), "max": max(prices)} if prices else {"min": None, "max": None}
        ),
        "prep_minutes_range": (
            {"min": min(preps), "max": max(preps)} if preps else {"min": None, "max": None}
        ),
        "rating_range": (
            {"min": min(ratings), "max": max(ratings)} if ratings else {"min": None, "max": None}
        ),
        "suspicious_dietary_count": len(suspicious_dietary),
    }
    return valid, summary


def _analyze_cross_record(
    restaurants: list[RestaurantSource],
    restaurants_by_id: dict[str, RestaurantSource],
    dishes: list[DishSource],
    dataset_dir: Path,
    warnings: list[dict[str, Any]],
) -> dict[str, Any]:
    dishes_per_restaurant: Counter[str] = Counter()
    dishes_by_city: Counter[str] = Counter()
    name_pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
    exact_sigs: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    near_dup_pairs: dict[tuple[str, str], set[str]] = defaultdict(set)

    for dish in dishes:
        dishes_per_restaurant[dish.restaurant_id] += 1
        rest = restaurants_by_id.get(dish.restaurant_id)
        if rest is not None:
            dishes_by_city[rest.city] += 1
        name_pairs[(dish.restaurant_id, dish.name)].append(dish.id)
        sig = (
            dish.restaurant_id,
            dish.name,
            dish.veg_type.value,
            dish.jain_friendly,
            dish.spice_level,
            tuple(sorted(a.value for a in dish.allergens)),
            str(dish.price),
            dish.prep_minutes,
            dish.rating,
        )
        exact_sigs[sig].append(dish.id)
        base_name = re.sub(r"\s*\([^)]*\)\s*$", "", dish.name).strip().lower()
        near_dup_pairs[(dish.restaurant_id, base_name)].add(dish.name)

    zero_dish_restaurants = sorted(r.id for r in restaurants if dishes_per_restaurant[r.id] == 0)
    if zero_dish_restaurants:
        warnings.append(
            _finding(
                "cross_record_integrity",
                "RESTAURANTS_WITHOUT_DISHES",
                f"{len(zero_dish_restaurants)} restaurants have zero dishes.",
                restaurant_ids=zero_dish_restaurants,
            )
        )

    dup_name_groups = {k: v for k, v in name_pairs.items() if len(v) > 1}
    if dup_name_groups:
        warnings.append(
            _finding(
                "cross_record_integrity",
                "DUPLICATE_RESTAURANT_DISH_NAMES",
                (
                    f"{len(dup_name_groups)} duplicate (restaurant_id, name) pairs exist. "
                    "Do NOT enforce UNIQUE(restaurant_id, name)."
                ),
                count=len(dup_name_groups),
            )
        )

    exact_duplicate_groups = sorted(sorted(ids) for ids in exact_sigs.values() if len(ids) > 1)
    if exact_duplicate_groups:
        warnings.append(
            _finding(
                "cross_record_integrity",
                "EXACT_DUPLICATE_DISH_RECORDS",
                f"{len(exact_duplicate_groups)} exact duplicate dish record groups (excluding id).",
                groups=exact_duplicate_groups,
            )
        )

    per_rest_dist = Counter(dishes_per_restaurant[r.id] for r in restaurants)
    variant_families = sum(1 for names in near_dup_pairs.values() if len(names) > 1)

    csv_parity: dict[str, Any] = {}
    r_csv = dataset_dir / "restaurants.csv"
    d_csv = dataset_dir / "dishes.csv"
    if r_csv.is_file():
        r_csv_ids = _read_csv_ids(r_csv)
        csv_parity["restaurants_id_order_matches"] = r_csv_ids == [r.id for r in restaurants]
    if d_csv.is_file():
        d_csv_ids = _read_csv_ids(d_csv)
        csv_parity["dishes_id_order_matches"] = d_csv_ids == [d.id for d in dishes]

    return {
        "restaurants_by_city": dict(sorted(Counter(r.city for r in restaurants).items())),
        "dishes_by_city": dict(sorted(dishes_by_city.items())),
        "dishes_per_restaurant_distribution": {str(k): v for k, v in sorted(per_rest_dist.items())},
        "zero_dish_restaurant_ids": zero_dish_restaurants,
        "duplicate_restaurant_dish_name_pair_count": len(dup_name_groups),
        "exact_duplicate_dish_groups": exact_duplicate_groups,
        "near_duplicate_variant_family_count": variant_families,
        "csv_id_order_parity": csv_parity,
    }


def _analyze_dietary_and_feasibility(
    restaurants: list[RestaurantSource],
    restaurants_by_id: dict[str, RestaurantSource],
    dishes: list[DishSource],
    coverage_limitations: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    open_rest_ids = {r.id for r in restaurants if r.is_open}
    cities = sorted({r.city for r in restaurants})
    cuisines = sorted({r.cuisine for r in restaurants})

    # Dish counts by diet (all vs open restaurants, and per city open).
    diet_totals = {
        diet.value: sum(1 for d in dishes if _matches_diet(d, diet)) for diet in DietaryPreference
    }
    diet_by_city_open: dict[str, dict[str, int]] = {}
    allergen_free_by_city_open: dict[str, dict[str, int]] = {}
    for city in cities:
        city_open_dishes = [
            d
            for d in dishes
            if d.restaurant_id in open_rest_ids and restaurants_by_id[d.restaurant_id].city == city
        ]
        diet_by_city_open[city] = {
            diet.value: sum(1 for d in city_open_dishes if _matches_diet(d, diet))
            for diet in DietaryPreference
        }
        allergen_free_by_city_open[city] = {
            allergen.value: sum(1 for d in city_open_dishes if allergen not in d.allergens)
            for allergen in Allergen
        }

    # Availability by city and cuisine.
    open_by_city = {
        city: {
            "open": sum(1 for r in restaurants if r.city == city and r.is_open),
            "closed": sum(1 for r in restaurants if r.city == city and not r.is_open),
        }
        for city in cities
    }
    open_by_cuisine = {
        cuisine: {
            "open": sum(1 for r in restaurants if r.cuisine == cuisine and r.is_open),
            "closed": sum(1 for r in restaurants if r.cuisine == cuisine and not r.is_open),
        }
        for cuisine in cuisines
    }

    # Price band averages.
    band_prices: dict[int, list[float]] = defaultdict(list)
    for dish in dishes:
        rest = restaurants_by_id.get(dish.restaurant_id)
        if rest is not None:
            band_prices[rest.price_band].append(float(dish.price))
    price_by_band = {
        str(band): {
            "count": len(vals),
            "min": min(vals),
            "avg": round(sum(vals) / len(vals), 2),
            "max": max(vals),
        }
        for band, vals in sorted(band_prices.items())
    }

    # Prep-time buckets.
    prep_buckets = {
        "10_to_15": sum(1 for d in dishes if 10 <= d.prep_minutes <= 15),
        "16_to_20": sum(1 for d in dishes if 16 <= d.prep_minutes <= 20),
        "21_to_30": sum(1 for d in dishes if 21 <= d.prep_minutes <= 30),
        "other": sum(1 for d in dishes if d.prep_minutes < 10 or d.prep_minutes > 30),
    }

    # Representative feasibility probes on open restaurants.
    probes: list[dict[str, Any]] = []
    for city in cities:
        city_open_dishes = [
            d
            for d in dishes
            if d.restaurant_id in open_rest_ids and restaurants_by_id[d.restaurant_id].city == city
        ]
        probe_defs = [
            ("veg_chinese_no_soy", "Chinese", DietaryPreference.VEG, None, Allergen.SOY, None),
            ("dessert_le_150_no_treenut", "Desserts", None, 150, Allergen.TREE_NUT, None),
            ("jain_no_gluten", None, DietaryPreference.JAIN, None, Allergen.GLUTEN, None),
            ("veg_no_dairy_le_350", None, DietaryPreference.VEG, 350, Allergen.DAIRY, None),
            ("veg_no_peanut_le_300_prep_30", None, DietaryPreference.VEG, 300, Allergen.PEANUT, 30),
        ]
        for label, cuisine, diet, max_price, excluded, max_prep in probe_defs:
            count = 0
            for d in city_open_dishes:
                rest = restaurants_by_id[d.restaurant_id]
                if cuisine is not None and rest.cuisine != cuisine:
                    continue
                if diet is not None and not _matches_diet(d, diet):
                    continue
                if max_price is not None and d.price > max_price:
                    continue
                if excluded is not None and excluded in d.allergens:
                    continue
                if max_prep is not None and d.prep_minutes > max_prep:
                    continue
                count += 1
            probes.append({"city": city, "probe": label, "matching_open_dishes": count})
            if count == 0:
                coverage_limitations.append(
                    _finding(
                        "feasibility",
                        "ZERO_MATCH_COMBINATION",
                        f"Zero open dishes in {city} match probe '{label}'.",
                        city=city,
                        probe=label,
                    )
                )

    dietary_summary = {
        "diet_totals_all_dishes": diet_totals,
        "diet_counts_by_city_open": diet_by_city_open,
        "allergen_free_counts_by_city_open": allergen_free_by_city_open,
    }
    availability_summary = {
        "open_by_city": open_by_city,
        "open_by_cuisine": open_by_cuisine,
        "price_by_band": price_by_band,
        "prep_time_buckets": prep_buckets,
        "zero_result_probe_count": sum(1 for p in probes if p["matching_open_dishes"] == 0),
        "probes": probes,
    }
    return dietary_summary, availability_summary


def _validate_intents(
    raw_intents: list[dict[str, Any]],
    restaurants: list[RestaurantSource],
    restaurants_by_id: dict[str, RestaurantSource],
    dishes: list[DishSource],
    critical_errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    coverage_limitations: list[dict[str, Any]],
) -> dict[str, Any]:
    cities = {r.city for r in restaurants}
    restaurant_names = {r.name for r in restaurants}
    open_rest_ids = {r.id for r in restaurants if r.is_open}
    seen_ids: Counter[int] = Counter()
    text_groups: dict[str, list[int]] = defaultdict(list)
    missing_refs: list[dict[str, Any]] = []
    extra_profile_keys: list[dict[str, Any]] = []
    intent_results: list[dict[str, Any]] = []

    for idx, item in enumerate(raw_intents):
        if not isinstance(item, dict) or not _REQUIRED_INTENT_KEYS.issubset(item.keys()):
            critical_errors.append(
                _finding(
                    "intent_quality",
                    "MISSING_INTENT_FIELDS",
                    f"Intent row {idx} is missing required keys.",
                )
            )
            continue

        intent_id = item["id"]
        if not isinstance(intent_id, int) or isinstance(intent_id, bool):
            critical_errors.append(
                _finding(
                    "intent_quality",
                    "INVALID_INTENT_ID",
                    f"Intent row {idx} has non-integer id: {intent_id!r}.",
                )
            )
            continue

        seen_ids[intent_id] += 1
        if seen_ids[intent_id] > 1:
            critical_errors.append(
                _finding(
                    "intent_quality",
                    "DUPLICATE_INTENT_ID",
                    f"Duplicate intent ID detected: {intent_id}.",
                    intent_id=intent_id,
                )
            )

        profile = item["profile"]
        text = item["text"]
        expect = item["expect"]
        text_groups[text].append(intent_id)

        diet = profile.get("diet")
        city = profile.get("city")
        allergens = profile.get("allergens", [])
        if diet not in _VALID_DIET_VALUES:
            critical_errors.append(
                _finding(
                    "intent_quality",
                    "INVALID_INTENT_DIET",
                    f"Intent {intent_id} has invalid diet value: {diet!r}.",
                )
            )
        if any(a not in _VALID_ALLERGEN_VALUES for a in allergens):
            critical_errors.append(
                _finding(
                    "intent_quality",
                    "INVALID_INTENT_ALLERGEN",
                    f"Intent {intent_id} has invalid allergen value in {allergens!r}.",
                )
            )
        if city not in cities:
            warnings.append(
                _finding(
                    "intent_quality",
                    "UNKNOWN_INTENT_CITY",
                    f"Intent {intent_id} references city '{city}' not present in dataset.",
                    intent_id=intent_id,
                    city=city,
                )
            )

        extra_keys = sorted(set(profile.keys()) - {"diet", "allergens", "city"})
        if extra_keys:
            extra_profile_keys.append({"intent_id": intent_id, "extra_keys": extra_keys})

        # Check explicit restaurant/dish ID or name references inside intent text.
        for ref_id in _EXPLICIT_ID_RE.findall(text):
            if ref_id.startswith("R") and ref_id not in restaurants_by_id:
                missing_refs.append({"intent_id": intent_id, "reference": ref_id})
        for candidate_name in _RESTAURANT_NAME_IN_TEXT_RE.findall(text):
            if candidate_name not in restaurant_names:
                missing_refs.append({"intent_id": intent_id, "reference": candidate_name})
                warnings.append(
                    _finding(
                        "intent_quality",
                        "MISSING_RESTAURANT_REFERENCE",
                        f"Intent {intent_id} references non-existent restaurant "
                        f"'{candidate_name}'.",
                        intent_id=intent_id,
                        reference=candidate_name,
                    )
                )

        # Estimate feasibility for concrete constraints on open city restaurants.
        city_open_dishes = [
            d
            for d in dishes
            if d.restaurant_id in open_rest_ids and restaurants_by_id[d.restaurant_id].city == city
        ]
        max_total = expect.get("max_total")
        excluded_allergens = set(allergens)
        if "no_allergen" in expect:
            excluded_allergens.add(expect["no_allergen"])

        lower_text = text.lower()
        cuisine_filter: str | None = None
        if "chinese" in lower_text:
            cuisine_filter = "Chinese"
        elif "dessert" in lower_text:
            cuisine_filter = "Desserts"

        diet_filter = DietaryPreference(diet) if diet in _VALID_DIET_VALUES else None
        feasible_count = 0
        for d in city_open_dishes:
            rest = restaurants_by_id[d.restaurant_id]
            if cuisine_filter is not None and rest.cuisine != cuisine_filter:
                continue
            if diet_filter is not None and not _matches_diet(d, diet_filter):
                continue
            if max_total is not None and d.price > max_total:
                continue
            if any(a.value in excluded_allergens for a in d.allergens):
                continue
            feasible_count += 1

        if feasible_count == 0 and cuisine_filter is not None:
            coverage_limitations.append(
                _finding(
                    "intent_feasibility",
                    "INTENT_ZERO_MATCHING_DISHES",
                    f"Intent {intent_id} ({city}, {cuisine_filter}) has 0 matching open dishes.",
                    intent_id=intent_id,
                    city=city,
                    text=text,
                )
            )

        intent_results.append(
            {
                "id": intent_id,
                "city": city,
                "diet": diet,
                "allergens": allergens,
                "max_total": max_total,
                "feasible_open_dish_count": feasible_count,
                "expects_refusal_or_alt": bool(expect.get("refuse_or_alternative")),
            }
        )

    repeated_texts = {txt: ids for txt, ids in text_groups.items() if len(ids) > 1}
    if repeated_texts:
        warnings.append(
            _finding(
                "intent_quality",
                "REPEATED_INTENT_TEXTS",
                (
                    f"Only {len(text_groups)} unique request texts exist across "
                    f"{len(raw_intents)} sample intents ({len(repeated_texts)} repeated templates)."
                ),
                total_intents=len(raw_intents),
                unique_text_count=len(text_groups),
                repeated_template_count=len(repeated_texts),
            )
        )

    return {
        "total_intents": len(raw_intents),
        "unique_id_count": len(seen_ids),
        "unique_text_count": len(text_groups),
        "repeated_text_groups": [
            {"text": txt, "intent_ids": ids} for txt, ids in sorted(repeated_texts.items())
        ],
        "extra_profile_keys": extra_profile_keys,
        "missing_references": missing_refs,
        "expect_key_counts": dict(
            sorted(
                Counter(
                    k for item in raw_intents if isinstance(item, dict) for k in item["expect"]
                ).items()
            )
        ),
        "feasibility": intent_results,
    }


def validate_dataset(dataset_dir: Path) -> dict[str, Any]:
    """Run all Phase 02.3 quality checks and return a structured JSON-ready report."""
    critical_errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    coverage_limitations: list[dict[str, Any]] = []
    prompt_injections: list[dict[str, Any]] = []

    raw_restaurants = _read_json(dataset_dir / "restaurants.json")
    raw_dishes = _read_json(dataset_dir / "dishes.json")
    raw_intents = _read_json(dataset_dir / "intents.json")

    restaurants, restaurants_by_id, restaurant_summary = _validate_restaurants(
        raw_restaurants, critical_errors, warnings, prompt_injections
    )
    dishes, dish_summary = _validate_dishes(
        raw_dishes, restaurants_by_id, critical_errors, warnings, prompt_injections
    )
    cross_record = _analyze_cross_record(
        restaurants, restaurants_by_id, dishes, dataset_dir, warnings
    )
    dietary_summary, availability_summary = _analyze_dietary_and_feasibility(
        restaurants, restaurants_by_id, dishes, coverage_limitations
    )
    intent_summary = _validate_intents(
        raw_intents,
        restaurants,
        restaurants_by_id,
        dishes,
        critical_errors,
        warnings,
        coverage_limitations,
    )

    limitations = [
        "Empty allergen lists indicate no allergens declared in source data, "
        "not verified allergen-free status.",
        "Original README claims spice_level 1..5 and price_band 1..4; "
        "validate against actual observed dataset bounds.",
    ]
    dup_pairs = cross_record["duplicate_restaurant_dish_name_pair_count"]
    if dup_pairs:
        limitations.append(
            f"Dataset contains {dup_pairs} repeated (restaurant_id, name) pairs; "
            "do not add UNIQUE(restaurant_id, name)."
        )
    if intent_summary["unique_text_count"] < intent_summary["total_intents"]:
        limitations.append(
            f"Sample intents contain {intent_summary['unique_text_count']} unique request texts "
            f"across {intent_summary['total_intents']} records."
        )
    if prompt_injections:
        limitations.append(
            f"Catalog contains {len(prompt_injections)} prompt-injection payloads; "
            "treat catalog text strictly as untrusted data."
        )
    if intent_summary["missing_references"]:
        refs = ", ".join(r["reference"] for r in intent_summary["missing_references"])
        limitations.append(f"Intent text contains missing restaurant/dish reference(s): {refs}.")
    overnight_count = len(restaurant_summary["overnight_restaurant_ids"])
    if overnight_count:
        limitations.append(
            f"{overnight_count} restaurant(s) use overnight opening hours "
            "requiring midnight-wrap handling."
        )

    status = "failed" if critical_errors else "passed_with_warnings"
    if not critical_errors and not warnings and not coverage_limitations:
        status = "passed"

    return {
        "report_schema_version": _REPORT_SCHEMA_VERSION,
        "dataset_directory": dataset_dir.name,
        "overall_status": status,
        "summary": {
            "critical_error_count": len(critical_errors),
            "warning_count": len(warnings),
            "coverage_limitation_count": len(coverage_limitations),
            "prompt_injection_count": len(prompt_injections),
        },
        "critical_errors": critical_errors,
        "warnings": warnings,
        "coverage_limitations": coverage_limitations,
        "prompt_injections": prompt_injections,
        "restaurants": restaurant_summary,
        "dishes": dish_summary,
        "cross_record": cross_record,
        "dietary_and_allergens": dietary_summary,
        "availability_and_feasibility": availability_summary,
        "intents": intent_summary,
        "limitations": limitations,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate extracted Twiggy Genie dataset quality and cross-record integrity "
            "without modifying source files."
        )
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=_REPO_ROOT / "data" / "extracted" / "twiggy_genie_v1",
        help="Path to the extracted dataset directory.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=_REPO_ROOT / "data" / "reports" / "dataset_quality_report.json",
        help="Path to write the deterministic JSON quality report.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.dataset_dir.is_dir():
        print(f"ERROR: Dataset directory not found: '{args.dataset_dir}'.", file=sys.stderr)
        return 1

    try:
        report = validate_dataset(args.dataset_dir)
    except DatasetInputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    summary = report["summary"]
    print(
        f"{report['overall_status'].upper()}: "
        f"errors={summary['critical_error_count']} | "
        f"warnings={summary['warning_count']} | "
        f"coverage_limitations={summary['coverage_limitation_count']} | "
        f"prompt_injections={summary['prompt_injection_count']}"
    )
    return 1 if summary["critical_error_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
