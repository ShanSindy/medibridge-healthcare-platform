"""Appointment scheduling endpoints."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import errors as pg_errors
from sqlalchemy import exc as sa_exc

from appointment_service import (
    cancel_appointment,
    create_appointment,
    get_all_appointments,
    get_appointment_by_id,
    update_appointment,
)
from auth_dependencies import require_permission
from db_errors import raise_for_constraint
from models import Appointment, AppointmentCreate, AppointmentUpdate

router = APIRouter()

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
def create_appointment_endpoint(appointment: AppointmentCreate):
    try:
        return create_appointment(appointment)
    except INTEGRITY_ERRORS as exc:
        raise_for_constraint(exc, APPOINTMENT_CREATE_CONSTRAINTS)


@router.get(
    "/appointments",
    response_model=list[Appointment],
    tags=["Appointments"],
    dependencies=[Depends(require_permission("appointments:read"))],
)
def list_appointments_endpoint(
    patient_id: int | None = None,
    provider_id: int | None = None,
    status: Literal["scheduled", "completed", "cancelled"] | None = None,
):
    return get_all_appointments(
        patient_id=patient_id,
        provider_id=provider_id,
        status=status,
    )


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
def update_appointment_endpoint(
    appointment_id: int,
    appointment: AppointmentUpdate,
):
    try:
        updated_appointment = update_appointment(
            appointment_id,
            appointment,
        )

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
)
def cancel_appointment_endpoint(appointment_id: int):
    cancelled_appointment = cancel_appointment(appointment_id)

    if cancelled_appointment is None:
        raise HTTPException(
            status_code=404,
            detail="Appointment not found",
        )

    return cancelled_appointment
