"""
Appointment persistence.

Everything runs on the shared SQLAlchemy engine with its statement and lock timeouts.
Reads (get_all_appointments, get_appointment_by_id) use db_engine.read_only_connection():
PostgreSQL read-only transactions. Writes (create, update, cancel) use
db_engine.write_transaction(): one read-write transaction per write, committed when it
succeeds and rolled back when it raises. The overlap rule (migration 005) and the foreign
keys are enforced by PostgreSQL; their errors propagate as SQLAlchemy errors with the
psycopg error in `.orig`, and the appointments router translates the known ones.
"""

from sqlalchemy import bindparam, column, insert, select, table, update

from db_engine import read_only_connection, write_transaction
from models import AppointmentCreate, AppointmentUpdate

# The columns the reads select and the writes return, in the order of the returned
# dictionaries. Untyped, so values come back exactly as psycopg returns them
# (timezone-aware datetimes), as before.
APPOINTMENTS = table(
    "appointments",
    column("id"),
    column("patient_id"),
    column("provider_id"),
    column("starts_at"),
    column("ends_at"),
    column("status"),
    column("reason"),
    column("created_at"),
)


def create_appointment(appointment: AppointmentCreate) -> dict:
    """
    Insert a new appointment; PostgreSQL supplies id, status ('scheduled') and created_at.
    """
    statement = (
        insert(APPOINTMENTS)
        .values(
            patient_id=appointment.patient_id,
            provider_id=appointment.provider_id,
            starts_at=appointment.starts_at,
            ends_at=appointment.ends_at,
            reason=appointment.reason,
        )
        .returning(*APPOINTMENTS.c)
    )

    with write_transaction() as conn:
        row = conn.execute(statement).mappings().one()

    return dict(row)


def get_all_appointments(
    patient_id: int | None = None,
    provider_id: int | None = None,
    status: str | None = None,
) -> list[dict]:
    """
    Appointments ordered by start time, then id. Each filter that is not None must match
    exactly (status is case-sensitive); together they combine with AND. Nothing is
    excluded by default, cancelled and completed appointments included.
    """
    conditions = []
    params: dict[str, object] = {}

    if patient_id is not None:
        conditions.append(APPOINTMENTS.c.patient_id == bindparam("patient_id"))
        params["patient_id"] = patient_id

    if provider_id is not None:
        conditions.append(APPOINTMENTS.c.provider_id == bindparam("provider_id"))
        params["provider_id"] = provider_id

    if status is not None:
        conditions.append(APPOINTMENTS.c.status == bindparam("status"))
        params["status"] = status

    query = (
        select(APPOINTMENTS)
        .where(*conditions)
        .order_by(APPOINTMENTS.c.starts_at, APPOINTMENTS.c.id)
    )

    with read_only_connection() as conn:
        rows = conn.execute(query, params).mappings().all()

    return [dict(row) for row in rows]


def get_appointment_by_id(appointment_id: int) -> dict | None:
    """The appointment with this id, or None."""
    query = select(APPOINTMENTS).where(APPOINTMENTS.c.id == bindparam("appointment_id"))

    with read_only_connection() as conn:
        row = conn.execute(query, {"appointment_id": appointment_id}).mappings().one_or_none()

    return dict(row) if row is not None else None


def update_appointment(
    appointment_id: int,
    appointment: AppointmentUpdate,
) -> dict | None:
    """
    Replace the times, status and reason (an omitted reason becomes NULL, as before).
    Returns None if the appointment does not exist.
    """
    statement = (
        update(APPOINTMENTS)
        .where(APPOINTMENTS.c.id == appointment_id)
        .values(
            starts_at=appointment.starts_at,
            ends_at=appointment.ends_at,
            status=appointment.status,
            reason=appointment.reason,
        )
        .returning(*APPOINTMENTS.c)
    )

    with write_transaction() as conn:
        row = conn.execute(statement).mappings().one_or_none()

    return dict(row) if row is not None else None


def cancel_appointment(appointment_id: int) -> dict | None:
    """
    Set the status to 'cancelled', whatever it was; nothing else changes.
    Returns None if the appointment does not exist.
    """
    statement = (
        update(APPOINTMENTS)
        .where(APPOINTMENTS.c.id == appointment_id)
        .values(status="cancelled")
        .returning(*APPOINTMENTS.c)
    )

    with write_transaction() as conn:
        row = conn.execute(statement).mappings().one_or_none()

    return dict(row) if row is not None else None
