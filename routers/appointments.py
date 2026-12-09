"""Appointment scheduling endpoints."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from psycopg import errors as pg_errors
from pydantic import AfterValidator
from sqlalchemy import exc as sa_exc

from appointment_service import (
    AppointmentConflict,
    cancel_appointment,
    create_appointment,
    get_all_appointments,
    get_appointment_by_id,
    get_appointment_schedule,
    update_appointment,
)
from auth_dependencies import get_current_user, require_permission
from db_errors import raise_for_constraint
from models import (
    Appointment,
    AppointmentCancel,
    AppointmentCreate,
    AppointmentListItem,
    AppointmentUpdate,
)
from permissions import get_allowed_roles

router = APIRouter()

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
# PostgreSQL's OFFSET takes a bigint.
MAX_OFFSET = 9_223_372_036_854_775_807

# Constraint violations that are client errors, per operation. Anything not
# listed still propagates, so unexpected database errors are not masked. The service
# writes on the shared engine, so its errors arrive as SQLAlchemy IntegrityError (the
# psycopg error in `.orig`); the psycopg form itself is accepted too. raise_for_constraint
# maps only the constraints listed here and re-raises anything else unchanged.
APPOINTMENT_REFERENCE_CONSTRAINTS = {
    "appointments_patient_id_fkey": (404, "Patient not found"),
    "appointments_provider_id_fkey": (404, "Provider not found"),
}
APPOINTMENT_OVERLAP_CONSTRAINTS = {
    "appointments_no_provider_overlap": (
        409,
        "This provider already has a scheduled appointment during the requested time.",
    ),
}
APPOINTMENT_CREATE_CONSTRAINTS = {
    **APPOINTMENT_REFERENCE_CONSTRAINTS,
    **APPOINTMENT_OVERLAP_CONSTRAINTS,
}
INTEGRITY_ERRORS = (pg_errors.IntegrityError, sa_exc.IntegrityError)

CONFLICT_RESPONSE = {
    "description": (
        "The appointment changed since the client read it (code appointment_version_conflict), "
        "or its status does not allow the change (code appointment_state_conflict). "
        "Nothing was written. The provider scheduling conflict has no code."
    ),
    "content": {
        "application/json": {
            "example": {
                "detail": "This appointment was changed by someone else since you loaded it.",
                "code": "appointment_version_conflict",
            }
        }
    },
}


def _conflict_response(exc: AppointmentConflict) -> JSONResponse:
    """A 409 whose `detail` is a string like every other error and whose `code` is stable."""
    return JSONResponse(status_code=409, content={"detail": exc.message, "code": exc.code})


@router.post(
    "/appointments",
    response_model=Appointment,
    status_code=201,
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:write"))],
    responses={
        409: {
            "description": "Provider scheduling conflict",
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "This provider already has a scheduled "
                            "appointment during the requested time."
                        )
                    }
                }
            },
        }
    },
)
def create_appointment_endpoint(
    appointment: AppointmentCreate,
    current_user: dict = Depends(get_current_user),
):
    try:
        return create_appointment(appointment, actor_id=current_user["id"])
    except INTEGRITY_ERRORS as exc:
        raise_for_constraint(exc, APPOINTMENT_CREATE_CONSTRAINTS)


def _require_timezone(value: datetime | None) -> datetime | None:
    if value is not None and value.utcoffset() is None:
        raise ValueError("must include a timezone offset, such as Z or +02:00")
    return value


TimezoneAwareDatetime = Annotated[datetime | None, AfterValidator(_require_timezone)]


@router.get(
    "/appointments",
    response_model=list[AppointmentListItem],
    response_model_exclude_unset=True,
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:read"))],
)
def list_appointments_endpoint(
    response: Response,
    current_user: dict = Depends(get_current_user),
    patient_id: int | None = None,
    provider_id: int | None = None,
    status: Literal["scheduled", "completed", "cancelled"] | None = None,
    starts_from: TimezoneAwareDatetime = None,
    starts_before: TimezoneAwareDatetime = None,
    limit: Annotated[int | None, Query(ge=1, le=MAX_PAGE_SIZE)] = None,
    offset: Annotated[int | None, Query(ge=0, le=MAX_OFFSET)] = None,
    sort: Literal["starts_at"] | None = None,
    include_details: bool = False,
):
    """
    Appointments ordered by starts_at, then id. Without any parameter below the response
    is the unchanged full list.

    - starts_from (inclusive) and starts_before (exclusive) bound starts_at; both need a
      timezone offset, and the range must not be empty or inverted.
    - limit (1-100) and offset (>= 0) page the list; offset alone uses a page of 25.
    - sort accepts only starts_at, which is the default order.
    - include_details adds patient_name, provider_name and provider_specialty. It needs
      the patients:read and providers:read permissions as well as appointments:read.

    A request that uses any parameter below returns X-Total-Count: the number of matching
    appointments, not just this page.
    """
    schedule_requested = (
        starts_from is not None
        or starts_before is not None
        or limit is not None
        or offset is not None
        or sort is not None
        or include_details
    )

    if not schedule_requested:
        return get_all_appointments(
            patient_id=patient_id,
            provider_id=provider_id,
            status=status,
        )

    if include_details:
        # Denied outright, never returned without the names: the permission map decides.
        for permission in ("patients:read", "providers:read"):
            if current_user["role"] not in get_allowed_roles(permission):
                raise HTTPException(status_code=403, detail="Insufficient permissions")

    if starts_from is not None and starts_before is not None and starts_before <= starts_from:
        raise HTTPException(
            status_code=422,
            detail="starts_before must be later than starts_from.",
        )

    paginated = limit is not None or offset is not None
    page_size = (limit if limit is not None else DEFAULT_PAGE_SIZE) if paginated else None

    items, total = get_appointment_schedule(
        patient_id=patient_id,
        provider_id=provider_id,
        status=status,
        starts_from=starts_from,
        starts_before=starts_before,
        limit=page_size,
        offset=offset or 0,
        include_details=include_details,
    )
    response.headers["X-Total-Count"] = str(total)
    return items


@router.get(
    "/appointments/{appointment_id}",
    response_model=Appointment,
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:read"))],
)
def get_appointment_endpoint(appointment_id: int):
    appointment = get_appointment_by_id(appointment_id)

    if appointment is None:
        raise HTTPException(
            status_code=404,
            detail="Appointment not found",
        )

    return appointment


@router.put(
    "/appointments/{appointment_id}",
    response_model=Appointment,
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:write"))],
    responses={409: CONFLICT_RESPONSE},
)
def update_appointment_endpoint(
    appointment_id: int,
    appointment: AppointmentUpdate,
    current_user: dict = Depends(get_current_user),
):
    try:
        updated_appointment = update_appointment(
            appointment_id,
            appointment,
            actor_id=current_user["id"],
        )

    except AppointmentConflict as exc:
        return _conflict_response(exc)
    except INTEGRITY_ERRORS as exc:
        raise_for_constraint(exc, APPOINTMENT_OVERLAP_CONSTRAINTS)

    if updated_appointment is None:
        raise HTTPException(
            status_code=404,
            detail="Appointment not found",
        )

    return updated_appointment


@router.patch(
    "/appointments/{appointment_id}/cancel",
    response_model=Appointment,
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:write"))],
    responses={409: CONFLICT_RESPONSE},
)
def cancel_appointment_endpoint(
    appointment_id: int,
    cancellation: AppointmentCancel | None = None,
    current_user: dict = Depends(get_current_user),
):
    try:
        cancelled_appointment = cancel_appointment(
            appointment_id,
            actor_id=current_user["id"],
            expected_version=cancellation.version if cancellation is not None else None,
        )
    except AppointmentConflict as exc:
        return _conflict_response(exc)

    if cancelled_appointment is None:
        raise HTTPException(
            status_code=404,
            detail="Appointment not found",
        )

    return cancelled_appointment
