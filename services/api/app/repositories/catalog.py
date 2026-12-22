"""Restaurant and Dish repositories including deterministic dataset upserts."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, literal, not_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.db.models import DishModel, RestaurantModel
from app.schemas import DishSource, RestaurantSource


@dataclass(frozen=True)
class UpsertCounts:
    """Summary of records changed during an idempotent dataset upsert."""

    inserted: int = 0
    updated: int = 0
    unchanged: int = 0


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters so user searches match literal text."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class RestaurantRepository:
    """Data-access operations for catalog restaurants."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, restaurant_id: str) -> RestaurantModel | None:
        return self._session.get(RestaurantModel, restaurant_id)

    def list_distinct_cities(self) -> list[str]:
        """Return deterministically ordered distinct cities from persisted restaurants."""
        stmt = select(RestaurantModel.city).distinct().order_by(RestaurantModel.city.asc())
        return list(self._session.scalars(stmt).all())

    def list_distinct_cuisines(self) -> list[str]:
        """Return deterministically ordered distinct cuisines from persisted restaurants."""
        stmt = select(RestaurantModel.cuisine).distinct().order_by(RestaurantModel.cuisine.asc())
        return list(self._session.scalars(stmt).all())

    def list_distinct_open_hours(self) -> list[str]:
        """Return distinct raw opening-hour strings for schedule-based SQL filtering."""
        stmt = select(RestaurantModel.open_hours).distinct()
        return list(self._session.scalars(stmt).all())

    def search_restaurants(
        self,
        *,
        city: str | None = None,
        cuisine: str | None = None,
        search: str | None = None,
        min_rating: float | None = None,
        max_price_band: int | None = None,
        operational_only: bool = False,
        allowed_open_hours: list[str] | None = None,
        sort_by: str = "rating",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[RestaurantModel], int]:
        """Execute parameterized filtering, counting, deterministic sorting, and pagination."""
        stmt = select(RestaurantModel)

        if city is not None:
            stmt = stmt.where(func.lower(RestaurantModel.city) == city.lower())
        if cuisine is not None:
            stmt = stmt.where(func.lower(RestaurantModel.cuisine) == cuisine.lower())
        if search is not None:
            escaped = _escape_like(search)
            stmt = stmt.where(RestaurantModel.name.ilike(f"%{escaped}%", escape="\\"))
        if min_rating is not None:
            stmt = stmt.where(RestaurantModel.rating >= min_rating)
        if max_price_band is not None:
            stmt = stmt.where(RestaurantModel.price_band <= max_price_band)
        if operational_only:
            stmt = stmt.where(RestaurantModel.is_open.is_(True))
        if allowed_open_hours is not None:
            if not allowed_open_hours:
                return [], 0
            stmt = stmt.where(RestaurantModel.open_hours.in_(allowed_open_hours))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int(self._session.scalar(count_stmt) or 0)
        if total == 0:
            return [], 0

        sort_column_map = {
            "rating": RestaurantModel.rating,
            "name": func.lower(RestaurantModel.name),
            "price_band": RestaurantModel.price_band,
        }
        sort_col = sort_column_map[sort_by]
        primary_order = sort_col.desc() if sort_order == "desc" else sort_col.asc()

        # Secondary ordering by restaurant ID keeps pagination stable across ties.
        paged_stmt = (
            stmt.order_by(primary_order, RestaurantModel.id.asc()).limit(limit).offset(offset)
        )
        items = list(self._session.scalars(paged_stmt).all())
        return items, total

    def list_filtered(
        self,
        *,
        city: str | None = None,
        cuisine: str | None = None,
        is_open: bool | None = None,
        price_band: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[RestaurantModel]:
        stmt = select(RestaurantModel)
        if city is not None:
            stmt = stmt.where(RestaurantModel.city == city)
        if cuisine is not None:
            stmt = stmt.where(RestaurantModel.cuisine == cuisine)
        if is_open is not None:
            stmt = stmt.where(RestaurantModel.is_open.is_(is_open))
        if price_band is not None:
            stmt = stmt.where(RestaurantModel.price_band == price_band)
        stmt = stmt.order_by(RestaurantModel.id.asc()).limit(limit).offset(offset)
        return list(self._session.scalars(stmt).all())

    def upsert_many(self, records: list[RestaurantSource]) -> UpsertCounts:
        """Deterministically upsert validated restaurants by stable dataset ID."""
        if not records:
            return UpsertCounts()

        ids = [record.id for record in records]
        existing_map = {
            row.id: row
            for row in self._session.scalars(
                select(RestaurantModel).where(RestaurantModel.id.in_(ids))
            ).all()
        }

        inserted = updated = unchanged = 0
        for record in records:
            existing = existing_map.get(record.id)
            if existing is None:
                self._session.add(
                    RestaurantModel(
                        id=record.id,
                        name=record.name,
                        city=record.city,
                        cuisine=record.cuisine,
                        description=record.description,
                        lat=record.lat,
                        lng=record.lng,
                        rating=record.rating,
                        open_hours=record.open_hours,
                        is_open=record.is_open,
                        price_band=record.price_band,
                    )
                )
                inserted += 1
                continue

            fields = {
                "name": record.name,
                "city": record.city,
                "cuisine": record.cuisine,
                "description": record.description,
                "lat": record.lat,
                "lng": record.lng,
                "rating": record.rating,
                "open_hours": record.open_hours,
                "is_open": record.is_open,
                "price_band": record.price_band,
            }
            changed = any(getattr(existing, key) != value for key, value in fields.items())
            if changed:
                for key, value in fields.items():
                    setattr(existing, key, value)
                updated += 1
            else:
                unchanged += 1

        self._session.flush()
        return UpsertCounts(inserted=inserted, updated=updated, unchanged=unchanged)


class DishRepository:
    """Data-access operations for catalog dishes."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, dish_id: str) -> DishModel | None:
        return self._session.get(DishModel, dish_id)

    def get_by_ids(self, dish_ids: list[str]) -> list[DishModel]:
        """Fetch multiple dishes by ID in a single parameterized query."""
        if not dish_ids:
            return []
        stmt = select(DishModel).where(DishModel.id.in_(dish_ids))
        return list(self._session.scalars(stmt).all())

    def list_for_restaurant(
        self,
        restaurant_id: str,
        *,
        veg_type: str | None = None,
        jain_friendly: bool | None = None,
        max_price: Decimal | None = None,
        max_spice_level: int | None = None,
    ) -> list[DishModel]:
        stmt = select(DishModel).where(DishModel.restaurant_id == restaurant_id)
        if veg_type is not None:
            stmt = stmt.where(DishModel.veg_type == veg_type)
        if jain_friendly is not None:
            stmt = stmt.where(DishModel.jain_friendly.is_(jain_friendly))
        if max_price is not None:
            stmt = stmt.where(DishModel.price <= max_price)
        if max_spice_level is not None:
            stmt = stmt.where(DishModel.spice_level <= max_spice_level)
        stmt = stmt.order_by(DishModel.id.asc())
        return list(self._session.scalars(stmt).all())

    def search_menu_for_restaurant(
        self,
        restaurant_id: str,
        *,
        veg_type: str | None = None,
        jain_friendly: bool | None = None,
        min_spice_level: int | None = None,
        max_spice_level: int | None = None,
        exclude_allergens: list[str] | None = None,
        include_unknown_allergens: bool = False,
        max_price: Decimal | None = None,
        min_rating: float | None = None,
        search: str | None = None,
        sort_by: str = "rating",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DishModel], int]:
        """Filter, count, deterministically sort, and paginate dishes for one restaurant."""
        stmt = select(DishModel).where(DishModel.restaurant_id == restaurant_id)

        if veg_type is not None:
            stmt = stmt.where(DishModel.veg_type == veg_type)
        if jain_friendly is not None:
            stmt = stmt.where(DishModel.jain_friendly.is_(jain_friendly))
        if min_spice_level is not None:
            stmt = stmt.where(DishModel.spice_level >= min_spice_level)
        if max_spice_level is not None:
            stmt = stmt.where(DishModel.spice_level <= max_spice_level)
        if max_price is not None:
            stmt = stmt.where(DishModel.price <= max_price)
        if min_rating is not None:
            stmt = stmt.where(DishModel.rating >= min_rating)
        if search is not None:
            escaped = _escape_like(search)
            stmt = stmt.where(DishModel.name.ilike(f"%{escaped}%", escape="\\"))

        if exclude_allergens:
            bind = self._session.get_bind()
            dialect_name = bind.dialect.name if bind is not None else "sqlite"

            # Conservative allergen safety: when filtering allergens, exclude empty
            # ("unknown") declarations by default unless caller explicitly opts in.
            if not include_unknown_allergens:
                if dialect_name == "postgresql":
                    stmt = stmt.where(func.jsonb_array_length(DishModel.allergens) > 0)
                else:
                    stmt = stmt.where(func.json_array_length(DishModel.allergens) > 0)

            for allergen in exclude_allergens:
                if dialect_name == "postgresql":
                    stmt = stmt.where(
                        not_(DishModel.allergens.op("@>")(literal([allergen], type_=JSONB())))
                    )
                else:
                    je = func.json_each(DishModel.allergens).table_valued("value").alias()
                    match_stmt = select(literal(1)).select_from(je).where(je.c.value == allergen)
                    stmt = stmt.where(not_(match_stmt.exists()))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int(self._session.scalar(count_stmt) or 0)
        if total == 0:
            return [], 0

        sort_column_map = {
            "price": DishModel.price,
            "rating": DishModel.rating,
            "name": func.lower(DishModel.name),
            "spice_level": DishModel.spice_level,
        }
        sort_col = sort_column_map[sort_by]
        primary_order = sort_col.desc() if sort_order == "desc" else sort_col.asc()

        # Dish ID is always the final tie-breaker so pagination stays deterministic.
        paged_stmt = stmt.order_by(primary_order, DishModel.id.asc()).limit(limit).offset(offset)
        items = list(self._session.scalars(paged_stmt).all())
        return items, total

    def upsert_many(self, records: list[DishSource]) -> UpsertCounts:
        """Deterministically upsert validated dishes by stable dataset ID."""
        if not records:
            return UpsertCounts()

        ids = [record.id for record in records]
        existing_map = {
            row.id: row
            for row in self._session.scalars(select(DishModel).where(DishModel.id.in_(ids))).all()
        }

        inserted = updated = unchanged = 0
        for record in records:
            allergen_values = [a.value for a in record.allergens]
            existing = existing_map.get(record.id)
            if existing is None:
                self._session.add(
                    DishModel(
                        id=record.id,
                        restaurant_id=record.restaurant_id,
                        name=record.name,
                        veg_type=record.veg_type.value,
                        jain_friendly=record.jain_friendly,
                        spice_level=record.spice_level,
                        allergens=allergen_values,
                        price=record.price,
                        prep_minutes=record.prep_minutes,
                        rating=record.rating,
                    )
                )
                inserted += 1
                continue

            fields = {
                "restaurant_id": record.restaurant_id,
                "name": record.name,
                "veg_type": record.veg_type.value,
                "jain_friendly": record.jain_friendly,
                "spice_level": record.spice_level,
                "allergens": allergen_values,
                "price": record.price,
                "prep_minutes": record.prep_minutes,
                "rating": record.rating,
            }
            changed = any(getattr(existing, key) != value for key, value in fields.items())
            if changed:
                for key, value in fields.items():
                    setattr(existing, key, value)
                updated += 1
            else:
                unchanged += 1

        self._session.flush()
        return UpsertCounts(inserted=inserted, updated=updated, unchanged=unchanged)
