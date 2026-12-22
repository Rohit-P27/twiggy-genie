"""Transactional business logic for user profiles and saved delivery addresses."""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AddressModel, UserProfileModel
from app.repositories import UserRepository
from app.schemas.profile import AddressCreateRequest, AddressUpdateRequest, ProfileUpdateRequest

_REQUIRED_ADDRESS_FIELDS = frozenset(
    {
        "label",
        "recipient_name",
        "phone",
        "line1",
        "city",
        "state",
        "country",
        "pincode",
        "is_default",
    }
)


class AddressNotFoundError(LookupError):
    """Raised when an address does not exist or is not owned by the authenticated user."""


class ProfileValidationError(ValueError):
    """Raised when a profile or address update violates a cross-field or nullability rule."""


class DefaultAddressConflictError(RuntimeError):
    """Raised when a concurrent default-address update hits a uniqueness conflict."""


def get_or_create_profile(session: Session, *, user_id: uuid.UUID) -> UserProfileModel:
    """Fetch the authenticated user's profile, safely initializing defaults if absent."""
    repo = UserRepository(session)
    profile = repo.get_or_create_profile(user_id)
    session.commit()
    session.refresh(profile)
    return profile


def update_profile(
    session: Session,
    *,
    user_id: uuid.UUID,
    payload: ProfileUpdateRequest,
) -> UserProfileModel:
    """Apply explicit profile updates without resetting omitted fields.

    Keeps `user_profiles.default_address_id` and `addresses.is_default`
    synchronized inside the same transaction.
    """
    fields_set = payload.model_fields_set
    if "diet" in fields_set and payload.diet is None:
        raise ProfileValidationError("diet cannot be null.")
    if "allergens" in fields_set and payload.allergens is None:
        raise ProfileValidationError("allergens cannot be null.")

    repo = UserRepository(session)
    try:
        # Lock the user row on PostgreSQL to serialize default-address changes.
        if "default_address_id" in fields_set:
            repo.lock_user_for_update(user_id)

        profile = repo.get_or_create_profile(user_id)

        if "diet" in fields_set and payload.diet is not None:
            profile.dietary_preference = payload.diet.value
        if "allergens" in fields_set and payload.allergens is not None:
            profile.allergens = [item.value for item in payload.allergens]
        if "default_budget" in fields_set:
            profile.default_budget = payload.default_budget

        if "default_address_id" in fields_set:
            if payload.default_address_id is None:
                repo.clear_default_address(user_id)
                profile.default_address_id = None
            else:
                target = repo.get_address_for_user(
                    user_id=user_id,
                    address_id=payload.default_address_id,
                )
                if target is None:
                    session.rollback()
                    raise AddressNotFoundError("Address not found.")
                repo.clear_default_address(user_id)
                target.is_default = True
                profile.default_address_id = target.id

        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DefaultAddressConflictError(
            "Concurrent profile or default-address update conflicted; please retry."
        ) from exc

    session.refresh(profile)
    return profile


def create_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    payload: AddressCreateRequest,
) -> AddressModel:
    """Create a saved delivery address owned by `user_id`."""
    repo = UserRepository(session)
    try:
        if payload.is_default:
            repo.lock_user_for_update(user_id)

        address = repo.add_address(
            user_id=user_id,
            label=payload.label,
            recipient_name=payload.recipient_name,
            phone=payload.phone,
            line1=payload.line1,
            line2=payload.line2,
            landmark=payload.landmark,
            city=payload.city,
            state=payload.state,
            country=payload.country,
            pincode=payload.pincode,
            lat=payload.lat,
            lng=payload.lng,
            is_default=payload.is_default,
        )
        if payload.is_default:
            profile = repo.get_or_create_profile(user_id)
            profile.default_address_id = address.id
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DefaultAddressConflictError(
            "Concurrent default-address update conflicted; please retry."
        ) from exc

    session.refresh(address)
    return address


def list_addresses(session: Session, *, user_id: uuid.UUID) -> list[AddressModel]:
    """Return all saved delivery addresses owned by `user_id`."""
    return UserRepository(session).list_addresses_for_user(user_id)


def get_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
) -> AddressModel:
    """Return a single address only if it belongs to `user_id`."""
    address = UserRepository(session).get_address_for_user(
        user_id=user_id,
        address_id=address_id,
    )
    if address is None:
        raise AddressNotFoundError("Address not found.")
    return address


def update_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
    payload: AddressUpdateRequest,
) -> AddressModel:
    """Update explicit fields on a user-owned address and validate merged coordinates."""
    fields_set = payload.model_fields_set
    for field_name in _REQUIRED_ADDRESS_FIELDS:
        if field_name in fields_set and getattr(payload, field_name) is None:
            raise ProfileValidationError(f"{field_name} cannot be null.")

    repo = UserRepository(session)
    try:
        if "is_default" in fields_set:
            repo.lock_user_for_update(user_id)

        address = repo.get_address_for_user(user_id=user_id, address_id=address_id)
        if address is None:
            raise AddressNotFoundError("Address not found.")

        next_lat = payload.lat if "lat" in fields_set else address.lat
        next_lng = payload.lng if "lng" in fields_set else address.lng
        if (next_lat is None) != (next_lng is None):
            raise ProfileValidationError(
                "lat and lng must either both be provided or both be omitted."
            )

        for field_name in (
            "label",
            "recipient_name",
            "phone",
            "line1",
            "line2",
            "landmark",
            "city",
            "state",
            "country",
            "pincode",
        ):
            if field_name in fields_set:
                setattr(address, field_name, getattr(payload, field_name))

        if "lat" in fields_set:
            address.lat = payload.lat
        if "lng" in fields_set:
            address.lng = payload.lng

        if "is_default" in fields_set and payload.is_default is not None:
            profile = repo.get_or_create_profile(user_id)
            if payload.is_default:
                repo.clear_default_address(user_id)
                address.is_default = True
                profile.default_address_id = address.id
            else:
                address.is_default = False
                if profile.default_address_id == address.id:
                    profile.default_address_id = None

        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DefaultAddressConflictError(
            "Concurrent default-address update conflicted; please retry."
        ) from exc

    session.refresh(address)
    return address


def delete_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
) -> None:
    """Delete a user-owned address and keep `user_profiles.default_address_id` valid."""
    repo = UserRepository(session)
    repo.lock_user_for_update(user_id)
    deleted = repo.delete_address_for_user(user_id=user_id, address_id=address_id)
    if not deleted:
        session.rollback()
        raise AddressNotFoundError("Address not found.")
    session.commit()


def set_default_address(
    session: Session,
    *,
    user_id: uuid.UUID,
    address_id: uuid.UUID,
) -> AddressModel:
    """Atomically switch the user's default address and sync profile reference."""
    repo = UserRepository(session)
    try:
        repo.lock_user_for_update(user_id)
        address = repo.set_default_address(user_id=user_id, address_id=address_id)
        if address is None:
            session.rollback()
            raise AddressNotFoundError("Address not found.")
        profile = repo.get_or_create_profile(user_id)
        profile.default_address_id = address.id
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DefaultAddressConflictError(
            "Concurrent default-address update conflicted; please retry."
        ) from exc

    session.refresh(address)
    return address
