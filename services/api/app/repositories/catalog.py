"""Restaurant and Dish repositories including deterministic dataset upserts."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DishModel, RestaurantModel
from app.schemas import DishSource, RestaurantSource


@dataclass(frozen=True)
class UpsertCounts:
    """Summary of records changed during an idempotent dataset upsert."""

    inserted: int = 0
    updated: int = 0
    unchanged: int = 0


class RestaurantRepository:
    """Data-access operations for catalog restaurants."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, restaurant_id: str) -> RestaurantModel | None:
        return self._session.get(RestaurantModel, restaurant_id)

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
