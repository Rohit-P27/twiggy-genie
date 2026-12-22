"""User, UserProfile, and Address repositories with strict user scoping."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AddressModel, UserModel, UserProfileModel
from app.repositories.exceptions import OwnershipIntegrityError


class UserRepository:
    """Data-access operations for user accounts, profiles, and saved addresses."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: uuid.UUID) -> UserModel | None:
        return self._session.get(UserModel, user_id)

    def get_by_email(self, email: str) -> UserModel | None:
        normalized = email.strip().lower()
        stmt = select(UserModel).where(UserModel.email == normalized)
        return self._session.scalar(stmt)

    def create(
        self,
        *,
        name: str,
        email: str,
        password_hash: str,
        is_active: bool = True,
    ) -> UserModel:
        user = UserModel(
            name=name,
            email=email.strip().lower(),
            password_hash=password_hash,
            is_active=is_active,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def get_profile(self, user_id: uuid.UUID) -> UserProfileModel | None:
        stmt = select(UserProfileModel).where(UserProfileModel.user_id == user_id)
        return self._session.scalar(stmt)

    def lock_user_for_update(self, user_id: uuid.UUID) -> None:
        """Serialize concurrent per-user default-address mutations in PostgreSQL."""
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            self._session.execute(
                select(UserModel.id).where(UserModel.id == user_id).with_for_update()
            )

    def get_or_create_profile(self, user_id: uuid.UUID) -> UserProfileModel:
        """Return the user's profile, safely creating a default row if missing."""
        profile = self.get_profile(user_id)
        if profile is not None:
            return profile

        profile = UserProfileModel(
            user_id=user_id,
            dietary_preference="veg",
            allergens=[],
        )
        try:
            with self._session.begin_nested():
                self._session.add(profile)
                self._session.flush()
            return profile
        except IntegrityError:
            existing = self.get_profile(user_id)
            if existing is None:
                raise
            return existing

    def upsert_profile(
        self,
        *,
        user_id: uuid.UUID,
        dietary_preference: str = "veg",
        allergens: list[str] | None = None,
        city: str | None = None,
        default_budget: Decimal | None = None,
        default_address_id: uuid.UUID | None = None,
    ) -> UserProfileModel:
        if default_address_id is not None:
            owned_address = self.get_address_for_user(
                user_id=user_id,
                address_id=default_address_id,
            )
            if owned_address is None:
                raise OwnershipIntegrityError(
                    f"Address '{default_address_id}' does not belong to user '{user_id}'."
                )

        profile = self.get_profile(user_id)
        if profile is None:
            profile = UserProfileModel(
                user_id=user_id,
                dietary_preference=dietary_preference,
                allergens=list(allergens or []),
                city=city,
                default_budget=default_budget,
                default_address_id=default_address_id,
            )
            self._session.add(profile)
        else:
            profile.dietary_preference = dietary_preference
            profile.allergens = list(allergens or [])
            profile.city = city
            profile.default_budget = default_budget
            profile.default_address_id = default_address_id
        self._session.flush()
        return profile

    def list_addresses_for_user(self, user_id: uuid.UUID) -> list[AddressModel]:
        stmt = (
            select(AddressModel)
            .where(AddressModel.user_id == user_id)
            .order_by(AddressModel.is_default.desc(), AddressModel.created_at.asc())
        )
        return list(self._session.scalars(stmt).all())

    def get_address_for_user(
        self, *, user_id: uuid.UUID, address_id: uuid.UUID
    ) -> AddressModel | None:
        stmt = select(AddressModel).where(
            AddressModel.id == address_id,
            AddressModel.user_id == user_id,
        )
        return self._session.scalar(stmt)

    def add_address(
        self,
        *,
        user_id: uuid.UUID,
        line1: str,
        city: str,
        state: str,
        pincode: str,
        country: str = "India",
        label: str | None = None,
        recipient_name: str | None = None,
        phone: str | None = None,
        line2: str | None = None,
        landmark: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        is_default: bool = False,
    ) -> AddressModel:
        if is_default:
            self._clear_default_address(user_id)
        address = AddressModel(
            user_id=user_id,
            label=label,
            recipient_name=recipient_name,
            phone=phone,
            line1=line1,
            line2=line2,
            landmark=landmark,
            city=city,
            state=state,
            country=country,
            pincode=pincode,
            lat=lat,
            lng=lng,
            is_default=is_default,
        )
        self._session.add(address)
        self._session.flush()
        return address

    def set_default_address(
        self, *, user_id: uuid.UUID, address_id: uuid.UUID
    ) -> AddressModel | None:
        address = self.get_address_for_user(user_id=user_id, address_id=address_id)
        if address is None:
            return None
        self._clear_default_address(user_id)
        address.is_default = True
        self._session.flush()
        return address

    def delete_address_for_user(
        self,
        *,
        user_id: uuid.UUID,
        address_id: uuid.UUID,
    ) -> bool:
        """Delete a user-owned address after clearing any profile default reference.

        Clearing `default_address_id` explicitly ensures cross-dialect safety
        on SQLite (which lacks PostgreSQL 15+ column-scoped ON DELETE SET NULL).
        """
        address = self.get_address_for_user(user_id=user_id, address_id=address_id)
        if address is None:
            return False
        profile = self.get_profile(user_id)
        if profile is not None and profile.default_address_id == address_id:
            profile.default_address_id = None
            self._session.flush()
        self._session.delete(address)
        self._session.flush()
        return True

    def clear_default_address(self, user_id: uuid.UUID) -> None:
        """Clear `is_default` on any currently default address owned by the user."""
        self._clear_default_address(user_id)

    def _clear_default_address(self, user_id: uuid.UUID) -> None:
        stmt = (
            update(AddressModel)
            .where(AddressModel.user_id == user_id, AddressModel.is_default.is_(True))
            .values(is_default=False)
        )
        self._session.execute(stmt)
        self._session.flush()
