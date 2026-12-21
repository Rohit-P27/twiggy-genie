"""Deterministic, transactional dataset importer for Twiggy Genie v1 catalog data.

Reads validated restaurants and dishes from `data/extracted/twiggy_genie_v1/`,
validates every row using Phase 02.2 Pydantic contracts, and upserts restaurants
before dishes inside a single database transaction.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import ValidationError

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "services" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.repositories import DishRepository, RestaurantRepository, UpsertCounts  # noqa: E402
from app.schemas import DishSource, RestaurantSource  # noqa: E402


class DatasetImportError(RuntimeError):
    """Raised when dataset loading, validation, or transactional import fails."""


@dataclass(frozen=True)
class ImportSummary:
    """Exact counts reported after a dataset import run."""

    restaurants: UpsertCounts
    dishes: UpsertCounts
    dry_run: bool


def _load_json_list(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        raise DatasetImportError(f"Required dataset file not found: '{path}'.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DatasetImportError(f"Failed to read valid UTF-8 JSON from '{path}': {exc}") from exc
    if not isinstance(data, list):
        raise DatasetImportError(f"Expected top-level JSON list in '{path}'.")
    return data


def load_validated_catalog(
    dataset_dir: Path,
) -> tuple[list[RestaurantSource], list[DishSource]]:
    """Load and validate restaurants and dishes without modifying source files."""
    if not dataset_dir.is_dir():
        raise DatasetImportError(f"Dataset directory not found: '{dataset_dir}'.")

    raw_restaurants = _load_json_list(dataset_dir / "restaurants.json")
    raw_dishes = _load_json_list(dataset_dir / "dishes.json")

    restaurants: list[RestaurantSource] = []
    for idx, row in enumerate(raw_restaurants):
        try:
            restaurants.append(RestaurantSource.model_validate(row))
        except ValidationError as exc:
            raise DatasetImportError(
                f"Invalid restaurant at index {idx}: {exc.errors()[0]['msg']}"
            ) from exc

    dishes: list[DishSource] = []
    for idx, row in enumerate(raw_dishes):
        try:
            dishes.append(DishSource.model_validate(row))
        except ValidationError as exc:
            raise DatasetImportError(
                f"Invalid dish at index {idx}: {exc.errors()[0]['msg']}"
            ) from exc

    restaurant_ids = {r.id for r in restaurants}
    orphans = [d.id for d in dishes if d.restaurant_id not in restaurant_ids]
    if orphans:
        raise DatasetImportError(
            f"Dataset contains {len(orphans)} dish(es) referencing unknown restaurants: "
            f"{orphans[:5]}"
        )

    return restaurants, dishes


def import_catalog(
    *,
    dataset_dir: Path,
    database_url: str,
    dry_run: bool = False,
) -> ImportSummary:
    """Import restaurants then dishes inside a single atomic transaction."""
    restaurants, dishes = load_validated_catalog(dataset_dir)
    engine = create_db_engine(database_url)
    session_factory = create_session_factory(engine)

    try:
        with session_factory() as session:
            try:
                restaurant_counts = RestaurantRepository(session).upsert_many(restaurants)
                dish_counts = DishRepository(session).upsert_many(dishes)
                if dry_run:
                    session.rollback()
                else:
                    session.commit()
            except Exception:
                session.rollback()
                raise
    finally:
        engine.dispose()

    return ImportSummary(
        restaurants=restaurant_counts,
        dishes=dish_counts,
        dry_run=dry_run,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotently import verified Twiggy Genie catalog records into the database."
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=_REPO_ROOT / "data" / "extracted" / "twiggy_genie_v1",
        help="Path to the verified extracted dataset directory.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=os.environ.get("DATABASE_URL"),
        help="SQLAlchemy database URL (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and execute upserts inside a transaction, then roll back.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.database_url:
        print(
            "ERROR: DATABASE_URL is required (pass --database-url or set DATABASE_URL).",
            file=sys.stderr,
        )
        return 1

    try:
        summary = import_catalog(
            dataset_dir=args.dataset_dir,
            database_url=args.database_url,
            dry_run=args.dry_run,
        )
    except DatasetImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
