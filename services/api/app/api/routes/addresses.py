"""Authenticated saved delivery address CRUD routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.db.models import UserModel
from app.db.session import get_db_session
from app.schemas.profile import AddressCreateRequest, AddressResponse, AddressUpdateRequest
from app.services.profile_service import (
    AddressNotFoundError,
    DefaultAddressConflictError,
    ProfileValidationError,
    create_address,
    delete_address,
    get_address,
    list_addresses,
    set_default_address,
    update_address,
)

router = APIRouter(prefix="/api/addresses", tags=["addresses"])


@router.post(
    "",
    response_model=AddressResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a saved delivery address",
)
def post_address(
    payload: AddressCreateRequest,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> AddressResponse:
    """Create a new address owned strictly by the authenticated user."""
    try:
        address = create_address(session, user_id=current_user.id, payload=payload)
    except DefaultAddressConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return AddressResponse.from_orm_address(address)


@router.get(
    "",
    response_model=list[AddressResponse],
    status_code=status.HTTP_200_OK,
    summary="List the authenticated user's saved addresses",
)
def get_addresses(
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> list[AddressResponse]:
    """Return only addresses owned by the authenticated user."""
    addresses = list_addresses(session, user_id=current_user.id)
    return [AddressResponse.from_orm_address(item) for item in addresses]


@router.get(
    "/{address_id}",
    response_model=AddressResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single saved address",
)
def get_single_address(
    address_id: uuid.UUID,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> AddressResponse:
    """Return an address if owned by the current user; otherwise 404."""
    try:
        address = get_address(session, user_id=current_user.id, address_id=address_id)
    except AddressNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        ) from exc
    return AddressResponse.from_orm_address(address)


@router.put(
    "/{address_id}",
    response_model=AddressResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a saved address",
)
def put_address(
    address_id: uuid.UUID,
    payload: AddressUpdateRequest,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> AddressResponse:
    """Update explicitly provided fields on an address owned by the current user."""
    try:
        address = update_address(
            session,
            user_id=current_user.id,
            address_id=address_id,
            payload=payload,
        )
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
    return AddressResponse.from_orm_address(address)


@router.delete(
    "/{address_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a saved address",
)
def remove_address(
    address_id: uuid.UUID,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete an address owned by the current user (clears profile default if needed)."""
    try:
        delete_address(session, user_id=current_user.id, address_id=address_id)
    except AddressNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{address_id}/default",
    response_model=AddressResponse,
    status_code=status.HTTP_200_OK,
    summary="Set a saved address as the default delivery address",
)
def put_default_address(
    address_id: uuid.UUID,
    current_user: UserModel = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db_session),  # noqa: B008
) -> AddressResponse:
    """Atomically make the specified owned address the user's default."""
    try:
        address = set_default_address(session, user_id=current_user.id, address_id=address_id)
    except AddressNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        ) from exc
    except DefaultAddressConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return AddressResponse.from_orm_address(address)
