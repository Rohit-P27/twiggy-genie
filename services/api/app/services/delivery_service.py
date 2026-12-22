"""Deterministic, database-backed delivery distance and ETA estimation engine.

Uses the Haversine formula (IUGG mean Earth radius = 6371.0088 km) to compute
straight-line geographic distance between restaurant coordinates and a saved
customer delivery address. Actual road distance, traffic, weather, and courier
availability are NOT modeled; outputs are explicitly labeled as estimates.

This service is read-only and never creates `deliveries` rows or mutates orders.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import AddressModel, DishModel
from app.repositories import DishRepository, RestaurantRepository, UserRepository
from app.schemas.delivery import DEFAULT_DELIVERY_ESTIMATE_NOTE, DetailedDeliveryEstimateResponse
from app.services.profile_service import AddressNotFoundError
from app.services.restaurant_service import RestaurantNotFoundError

# IUGG mean Earth radius in kilometers.
EARTH_RADIUS_KM: float = 6371.0088
_DISTANCE_QUANT = Decimal("0.001")
_SPEED_QUANT = Decimal("0.01")


class DeliveryEstimateError(ValueError):
    """Base error for invalid delivery estimation inputs or configuration."""


class MissingCoordinatesError(DeliveryEstimateError):
    """Raised when a restaurant or delivery address lacks latitude/longitude."""


class InvalidCoordinatesError(DeliveryEstimateError):
    """Raised when coordinates are non-numeric, boolean, non-finite, or out of bounds."""


class InvalidDeliverySpeedError(DeliveryEstimateError):
    """Raised when configured or supplied average delivery speed is invalid."""


class InvalidDishSelectionError(DeliveryEstimateError):
    """Raised when dish selection is empty, missing in DB, or has invalid prep time."""


class CrossRestaurantDishError(DeliveryEstimateError):
    """Raised when any selected dish belongs to a different restaurant."""


def validate_coordinates(
    lat: float | Decimal | None,
    lng: float | Decimal | None,
    *,
    label: str,
) -> tuple[float, float]:
    """Validate latitude/longitude pairs without substituting defaults."""
    if lat is None or lng is None:
        raise MissingCoordinatesError(f"{label} is missing latitude or longitude coordinates.")
    if isinstance(lat, bool) or isinstance(lng, bool):
        raise InvalidCoordinatesError(f"{label} coordinates must not be booleans.")
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError) as exc:
        raise InvalidCoordinatesError(f"{label} coordinates must be valid numbers.") from exc

    if not (math.isfinite(lat_f) and math.isfinite(lng_f)):
        raise InvalidCoordinatesError(f"{label} coordinates must be finite numbers.")
    if not (-90.0 <= lat_f <= 90.0):
        raise InvalidCoordinatesError(f"{label} latitude must be between -90 and 90.")
    if not (-180.0 <= lng_f <= 180.0):
        raise InvalidCoordinatesError(f"{label} longitude must be between -180 and 180.")
    return lat_f, lng_f


def _haversine_raw_km(
    *,
    origin_lat: float | Decimal | None,
    origin_lng: float | Decimal | None,
    dest_lat: float | Decimal | None,
    dest_lng: float | Decimal | None,
) -> float:
    lat1, lng1 = validate_coordinates(origin_lat, origin_lng, label="Origin")
    lat2, lng2 = validate_coordinates(dest_lat, dest_lng, label="Destination")
    if lat1 == lat2 and lng1 == lng2:
        return 0.0

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)

    sin_half_phi = math.sin(delta_phi / 2.0)
    sin_half_lambda = math.sin(delta_lambda / 2.0)
    a = sin_half_phi * sin_half_phi + math.cos(phi1) * math.cos(phi2) * (
        sin_half_lambda * sin_half_lambda
    )
    # Clamp against floating-point drift slightly above 1.0 for antipodal points.
    a = min(1.0, max(0.0, a))
    central_angle = 2.0 * math.asin(math.sqrt(a))
    return EARTH_RADIUS_KM * central_angle


def calculate_haversine_distance_km(
    *,
    origin_lat: float | Decimal | None,
    origin_lng: float | Decimal | None,
    dest_lat: float | Decimal | None,
    dest_lng: float | Decimal | None,
) -> Decimal:
    """Compute straight-line Haversine distance in km (rounded to 3 decimal places)."""
    raw_km = _haversine_raw_km(
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        dest_lat=dest_lat,
        dest_lng=dest_lng,
    )
    if raw_km == 0.0:
        return Decimal("0.000")
    return Decimal(str(raw_km)).quantize(_DISTANCE_QUANT, rounding=ROUND_HALF_UP)


def validate_delivery_speed_kmh(average_speed_kmh: float | Decimal) -> Decimal:
    """Validate average delivery speed (km/h) strictly."""
    if isinstance(average_speed_kmh, bool):
        raise InvalidDeliverySpeedError("Average delivery speed must not be a boolean.")
    try:
        speed_f = float(average_speed_kmh)
    except (TypeError, ValueError) as exc:
        raise InvalidDeliverySpeedError("Average delivery speed must be numeric.") from exc

    if not math.isfinite(speed_f) or speed_f <= 0.0:
        raise InvalidDeliverySpeedError("Average delivery speed must be a finite positive number.")
    return Decimal(str(average_speed_kmh)).quantize(_SPEED_QUANT, rounding=ROUND_HALF_UP)


def calculate_travel_minutes(
    *,
    distance_km: float | Decimal,
    average_speed_kmh: float | Decimal,
) -> int:
    """Calculate travel time in whole minutes, rounding upward for nonzero distances."""
    speed = validate_delivery_speed_kmh(average_speed_kmh)
    if isinstance(distance_km, bool):
        raise DeliveryEstimateError("Distance must not be a boolean.")
    dist_f = float(distance_km)
    if not math.isfinite(dist_f) or dist_f < 0.0:
        raise DeliveryEstimateError("Distance must be a finite non-negative number.")
    if dist_f == 0.0:
        return 0

    minutes = (dist_f / float(speed)) * 60.0
    return max(1, math.ceil(minutes))


def calculate_prep_minutes(dishes: Sequence[DishModel]) -> int:
    """Return the maximum dish preparation time (parallel kitchen preparation)."""
    if not dishes:
        raise InvalidDishSelectionError("At least one dish must be selected for ETA estimation.")

    prep_times: list[int] = []
    for dish in dishes:
        prep = dish.prep_minutes
        if isinstance(prep, bool) or not isinstance(prep, int) or prep <= 0:
            raise InvalidDishSelectionError(
                f"Dish '{dish.id}' has invalid preparation duration: {prep!r}."
            )
        prep_times.append(prep)
    return max(prep_times)


def estimate_delivery(
    session: Session,
    *,
    restaurant_id: str,
    address_id: uuid.UUID,
    dish_ids: Sequence[str],
    user_id: uuid.UUID | None = None,
    average_speed_kmh: float | Decimal | None = None,
    settings: Settings | None = None,
    calculated_at: datetime | None = None,
) -> DetailedDeliveryEstimateResponse:
    """Compute a deterministic delivery distance and ETA estimate from DB entities.

    Enforces restaurant existence, address existence and optional user ownership,
    valid coordinates on both endpoints, dish existence, and single-restaurant
    dish membership. Never modifies database state or creates delivery rows.
    """
    if not dish_ids:
        raise InvalidDishSelectionError("At least one dish ID must be provided.")
    cleaned_ids = [dish_id.strip() for dish_id in dish_ids]
    if any(not dish_id for dish_id in cleaned_ids):
        raise InvalidDishSelectionError("Dish IDs must not be empty or whitespace-only.")
    unique_dish_ids = sorted(set(cleaned_ids))

    restaurant = RestaurantRepository(session).get_by_id(restaurant_id)
    if restaurant is None:
        raise RestaurantNotFoundError("Restaurant not found.")

    if user_id is not None:
        address = UserRepository(session).get_address_for_user(
            user_id=user_id,
            address_id=address_id,
        )
    else:
        address = session.get(AddressModel, address_id)
    if address is None:
        raise AddressNotFoundError("Address not found.")

    validate_coordinates(restaurant.lat, restaurant.lng, label="Restaurant")
    validate_coordinates(address.lat, address.lng, label="Delivery address")

    dishes = DishRepository(session).get_by_ids(unique_dish_ids)
    found_ids = {dish.id for dish in dishes}
    missing = sorted(set(unique_dish_ids) - found_ids)
    if missing:
        raise InvalidDishSelectionError(f"Unknown dish ID(s): {', '.join(missing)}.")

    foreign_dishes = sorted(dish.id for dish in dishes if dish.restaurant_id != restaurant.id)
    if foreign_dishes:
        raise CrossRestaurantDishError(
            f"Dish(es) do not belong to restaurant '{restaurant.id}': {', '.join(foreign_dishes)}."
        )

    resolved_speed = (
        average_speed_kmh
        if average_speed_kmh is not None
        else (settings or get_settings()).delivery_avg_speed_kmh
    )
    speed_decimal = validate_delivery_speed_kmh(resolved_speed)

    raw_distance_km = _haversine_raw_km(
        origin_lat=restaurant.lat,
        origin_lng=restaurant.lng,
        dest_lat=address.lat,
        dest_lng=address.lng,
    )
    distance_km = (
        Decimal("0.000")
        if raw_distance_km == 0.0
        else Decimal(str(raw_distance_km)).quantize(_DISTANCE_QUANT, rounding=ROUND_HALF_UP)
    )
    # Use unrounded raw_distance_km so any nonzero distance yields at least 1 minute.
    travel_minutes = calculate_travel_minutes(
        distance_km=raw_distance_km,
        average_speed_kmh=speed_decimal,
    )
    prep_minutes = calculate_prep_minutes(dishes)
    total_eta_minutes = prep_minutes + travel_minutes

    calc_utc: datetime | None = None
    estimated_at: datetime | None = None
    if calculated_at is not None:
        if calculated_at.tzinfo is None or calculated_at.utcoffset() is None:
            raise DeliveryEstimateError("Reference timestamp must be timezone-aware.")
        calc_utc = calculated_at.astimezone(UTC)
        estimated_at = calc_utc + timedelta(minutes=total_eta_minutes)

    return DetailedDeliveryEstimateResponse(
        restaurant_id=restaurant.id,
        address_id=address.id,
        distance_km=distance_km,
        average_speed_kmh=speed_decimal,
        prep_minutes=prep_minutes,
        travel_minutes=travel_minutes,
        total_eta_minutes=total_eta_minutes,
        is_estimate=True,
        estimate_note=DEFAULT_DELIVERY_ESTIMATE_NOTE,
        calculated_at=calc_utc,
        estimated_delivery_at=estimated_at,
    )
