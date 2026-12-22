"""Authenticated user profile routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.db.models import UserModel
from app.db.session import get_db_session
from app.schemas.profile import ProfileResponse, ProfileUpdateRequest
from app.services.profile_service import (
    AddressNotFoundError,
    DefaultAddressConflictError,
    ProfileValidationError,
    get_or_create_profile,
    update_profile,
)

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get(
    "",
    response_model=ProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve the authenticated user's profile",
)
def read_profile(
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> ProfileResponse:
    """Return (or lazily initialize) the current user's dietary and budget profile."""
    profile = get_or_create_profile(session, user_id=current_user.id)
    return ProfileResponse.from_orm_profile(profile)


@router.put(
    "",
    response_model=ProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Update the authenticated user's profile",
)
def put_profile(
    payload: ProfileUpdateRequest,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> ProfileResponse:
    """Update only explicitly provided profile fields while keeping unrelated fields intact."""
    try:
        profile = update_profile(session, user_id=current_user.id, payload=payload)
    except AddressNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        ) from exc
    except ProfileValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except DefaultAddressConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return ProfileResponse.from_orm_profile(profile)
