"""
Patient record endpoints.

Each write (create, update, delete) and its success audit event run in one
db_engine.write_transaction(): the audit row is inserted on the same connection, so the
patient change and its audit event commit together or not at all, and the response is
returned only after the commit. Rejected writes (missing patient, patient with
appointments) roll back and record no success event.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import delete, insert, update
from sqlalchemy import exc as sa_exc

from audit import log_audit_event
from auth_dependencies import get_current_user, require_permission
from db_engine import write_transaction
from db_errors import raise_for_constraint
from models import Patient, PatientCreate
from patient_service import PATIENTS, get_all_patients, get_patient_by_id, search_patients

router = APIRouter()

# Directory list paging: a page of 25 when only offset is given; OFFSET is a PostgreSQL
# bigint, so larger values are refused before they reach the database.
DEFAULT_PAGE_SIZE = 25
MAX_OFFSET = 2**63 - 1


def _page(limit: int | None, offset: int | None) -> tuple[int | None, int]:
    """(count, offset) for search_patients; count None means every match."""
    if limit is None and offset is None:
        return None, 0
    return (DEFAULT_PAGE_SIZE if limit is None else limit), (offset or 0)


# Constraint violations that are client errors, per operation. Anything not
# listed still propagates, so unexpected database errors are not masked. The
# writes run on the shared engine, so errors arrive as SQLAlchemy IntegrityError
# (psycopg's error in `.orig`); the mapping is by constraint name and covers
# ON DELETE RESTRICT (the current schema) and NO ACTION alike.
PATIENT_DELETE_CONSTRAINTS = {
    "appointments_patient_id_fkey": (
        409,
        "Patient has appointments and cannot be deleted.",
    ),
}


@router.get(
    "/patients",
    response_model=list[Patient],
    dependencies=[Depends(require_permission("patients:read"))],
)
def get_patients(
    response: Response,
    family: str | None = None,
    given: str | None = None,
    identifier: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0, le=MAX_OFFSET),
):
    """
    List patients, ordered by id.

    With no parameters, every patient is returned (no X-Total-Count header). Otherwise
    family and given are case-insensitive prefix matches, identifier matches an identifier
    value (`system|value` also matches the system), and limit (1-100) and offset page the
    matches; offset alone uses a page of 25, and a filtered request with neither returns
    every match. X-Total-Count gives the number of matches before paging.
    """
    if all(value is None for value in (family, given, identifier, limit, offset)):
        return get_all_patients()

    count, start = _page(limit, offset)
    rows, total = search_patients(
        family=family, given=given, identifier=identifier, count=count, offset=start
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get(
    "/patients/{patient_id}",
    response_model=Patient,
    dependencies=[Depends(require_permission("patients:read"))],
)
def get_patient(patient_id: int):
    patient = get_patient_by_id(patient_id)

    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")

    return patient


def _fields(patient: PatientCreate) -> dict:
    return {
        "first_name": patient.first_name,
        "last_name": patient.last_name,
        "date_of_birth": patient.date_of_birth,
        "gender": patient.gender,
    }


@router.post(
    "/patients",
    response_model=Patient,
    status_code=201,
    dependencies=[Depends(require_permission("patients:write"))],
)
def create_patient(
    patient: PatientCreate,
    current_user: dict = Depends(get_current_user),
):
    statement = insert(PATIENTS).values(**_fields(patient)).returning(*PATIENTS.c)

    with write_transaction() as conn:
        created = conn.execute(statement).mappings().one()
        log_audit_event(
            action="patient.create",
            resource_type="patient",
            resource_id=str(created["id"]),
            outcome="success",
            user_id=current_user["id"],
            details={"source": "api"},
            connection=conn,
        )

    return dict(created)


@router.delete(
    "/patients/{patient_id}",
    status_code=204,
    dependencies=[Depends(require_permission("patients:write"))],
)
def delete_patient(
    patient_id: int,
    current_user: dict = Depends(get_current_user),
):
    statement = delete(PATIENTS).where(PATIENTS.c.id == patient_id).returning(PATIENTS.c.id)

    with write_transaction() as conn:
        try:
            deleted_patient = conn.execute(statement).scalar_one_or_none()
        except sa_exc.IntegrityError as exc:
            raise_for_constraint(exc, PATIENT_DELETE_CONSTRAINTS)

        if deleted_patient is None:
            raise HTTPException(
                status_code=404,
                detail="Patient not found",
            )

        log_audit_event(
            user_id=current_user["id"],
            action="patient.delete",
            resource_type="patient",
            resource_id=str(patient_id),
            outcome="success",
            connection=conn,
        )


@router.put(
    "/patients/{patient_id}",
    response_model=Patient,
    dependencies=[Depends(require_permission("patients:write"))],
)
def update_patient(
    patient_id: int,
    patient: PatientCreate,
    current_user: dict = Depends(get_current_user),
):
    statement = (
        update(PATIENTS)
        .where(PATIENTS.c.id == patient_id)
        .values(**_fields(patient))
        .returning(*PATIENTS.c)
    )

    with write_transaction() as conn:
        updated = conn.execute(statement).mappings().one_or_none()

        if updated is None:
            raise HTTPException(
                status_code=404,
                detail="Patient not found",
            )

        log_audit_event(
            user_id=current_user["id"],
            action="patient.update",
            resource_type="patient",
            resource_id=str(patient_id),
            outcome="success",
            connection=conn,
        )

    return dict(updated)
