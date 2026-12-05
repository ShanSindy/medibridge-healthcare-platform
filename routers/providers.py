"""Provider directory endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError

from auth_dependencies import get_current_user, require_permission
from db_errors import raise_for_constraint
from models import Provider, ProviderCreate
from provider_service import (
    create_provider,
    delete_provider,
    get_all_providers,
    get_provider_by_id,
    search_providers,
    update_provider,
)

router = APIRouter()

# Directory list paging: a page of 25 when only offset is given; OFFSET is a PostgreSQL
# bigint, so larger values are refused before they reach the database.
DEFAULT_PAGE_SIZE = 25
MAX_OFFSET = 2**63 - 1


def _page(limit: int | None, offset: int | None) -> tuple[int | None, int]:
    """(count, offset) for search_providers; count None means every match."""
    if limit is None and offset is None:
        return None, 0
    return (DEFAULT_PAGE_SIZE if limit is None else limit), (offset or 0)


# Constraint violations that are client errors, per operation. The service writes on
# the shared engine, so they arrive as SQLAlchemy IntegrityError (the psycopg error in
# `.orig`); raise_for_constraint maps only the constraints listed here and re-raises
# anything else, so unexpected database errors are not masked. The delete mapping
# covers ON DELETE RESTRICT (the current schema) and ON DELETE NO ACTION alike: both
# name the same foreign key constraint.
PROVIDER_DELETE_CONSTRAINTS = {
    "appointments_provider_id_fkey": (
        409,
        "Provider has appointments and cannot be deleted.",
    ),
}
PROVIDER_WRITE_CONSTRAINTS = {
    "providers_email_key": (
        409,
        "A provider with this email already exists.",
    ),
}


@router.post(
    "/providers",
    response_model=Provider,
    status_code=201,
    tags=["Providers"],
    dependencies=[Depends(require_permission("providers:write"))],
)
def create_provider_endpoint(
    provider: ProviderCreate,
    current_user: dict = Depends(get_current_user),
):
    """
    Create a new healthcare provider.
    """
    try:
        return create_provider(provider, actor_id=current_user["id"])
    except IntegrityError as exc:
        raise_for_constraint(exc, PROVIDER_WRITE_CONSTRAINTS)


@router.get(
    "/providers",
    response_model=list[Provider],
    tags=["Providers"],
    dependencies=[Depends(require_permission("providers:read"))],
)
def list_providers_endpoint(
    response: Response,
    name: str | None = None,
    specialty: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0, le=MAX_OFFSET),
):
    """
    Retrieve healthcare providers, ordered by id.

    With no parameters, every provider is returned (no X-Total-Count header). Otherwise
    name matches a case-insensitive prefix of the first or the last name, specialty a
    case-insensitive prefix of the specialty, and limit (1-100) and offset page the matches;
    offset alone uses a page of 25, and a filtered request with neither returns every
    match. X-Total-Count gives the number of matches before paging.
    """
    if all(value is None for value in (name, specialty, limit, offset)):
        return get_all_providers()

    count, start = _page(limit, offset)
    rows, total = search_providers(name=name, specialty=specialty, count=count, offset=start)
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get(
    "/providers/{provider_id}",
    response_model=Provider,
    tags=["Providers"],
    dependencies=[Depends(require_permission("providers:read"))],
)
def get_provider_endpoint(provider_id: int):
    """
    Retrieve a healthcare provider by ID.
    """
    provider = get_provider_by_id(provider_id)

    if provider is None:
        raise HTTPException(
            status_code=404,
            detail="Provider not found",
        )

    return provider


@router.put(
    "/providers/{provider_id}",
    response_model=Provider,
    tags=["Providers"],
    dependencies=[Depends(require_permission("providers:write"))],
)
def update_provider_endpoint(
    provider_id: int,
    provider: ProviderCreate,
    current_user: dict = Depends(get_current_user),
):
    """
    Update an existing healthcare provider.
    """
    try:
        updated_provider = update_provider(provider_id, provider, actor_id=current_user["id"])
    except IntegrityError as exc:
        raise_for_constraint(exc, PROVIDER_WRITE_CONSTRAINTS)

    if updated_provider is None:
        raise HTTPException(
            status_code=404,
            detail="Provider not found",
        )

    return updated_provider


@router.delete(
    "/providers/{provider_id}",
    status_code=204,
    tags=["Providers"],
    dependencies=[Depends(require_permission("providers:write"))],
)
def delete_provider_endpoint(
    provider_id: int,
    current_user: dict = Depends(get_current_user),
):
    """
    Delete a healthcare provider by ID.
    """
    try:
        deleted = delete_provider(provider_id, actor_id=current_user["id"])
    except IntegrityError as exc:
        raise_for_constraint(exc, PROVIDER_DELETE_CONSTRAINTS)

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Provider not found",
        )

    return None
