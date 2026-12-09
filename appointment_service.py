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

from datetime import datetime

from sqlalchemy import bindparam, column, func, insert, select, table, update

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from models import AppointmentCreate, AppointmentUpdate

VERSION_CONFLICT = "appointment_version_conflict"
STATE_CONFLICT = "appointment_state_conflict"


class AppointmentConflict(Exception):
    """
    A write refused because of the appointment's current state, not its input: `code` is
    VERSION_CONFLICT when the client's version is stale, STATE_CONFLICT when the requested
    status change is not a supported transition. Nothing was written and no audit event
    was recorded. `message` is safe to return to the client.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _stale() -> AppointmentConflict:
    return AppointmentConflict(
        VERSION_CONFLICT,
        "This appointment was changed by someone else since you loaded it. "
        "Reload it and review the current details before trying again.",
    )


def _terminal(status: str, action: str) -> AppointmentConflict:
    return AppointmentConflict(
        STATE_CONFLICT,
        f"This appointment is {status}, so it cannot be {action}. "
        "Create a new appointment instead.",
    )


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
    column("version"),
)

# Name and specialty columns for the schedule's display fields. Inner joins: the foreign
# keys make every appointment's patient and provider exist. Identifiers (such as the MRN)
# are never read here.
PATIENT_NAMES = table("patients", column("id"), column("first_name"), column("last_name"))
PROVIDER_NAMES = table(
    "providers",
    column("id"),
    column("first_name"),
    column("last_name"),
    column("specialty"),
)


def _audit(conn, action: str, appointment_id: int, actor_id: int | None) -> None:
    """The success event, on the write's own connection: it commits or rolls back with it."""
    log_audit_event(
        action=action,
        resource_type="appointment",
        resource_id=str(appointment_id),
        outcome="success",
        user_id=actor_id,
        connection=conn,
    )


def create_appointment(appointment: AppointmentCreate, actor_id: int | None = None) -> dict:
    """
    Insert a new appointment; PostgreSQL supplies id, status ('scheduled') and created_at.
    The audit event is written in the same transaction.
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
        _audit(conn, "appointment.create", row["id"], actor_id)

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


def get_appointment_schedule(
    *,
    patient_id: int | None,
    provider_id: int | None,
    status: str | None,
    starts_from: datetime | None,
    starts_before: datetime | None,
    limit: int | None,
    offset: int,
    include_details: bool,
) -> tuple[list[dict], int]:
    """
    Appointments whose starts_at is in [starts_from, starts_before), with the exact-match
    filters combined by AND, ordered by starts_at then id. Returns one page of
    `limit` records after `offset` (all of them when limit is None), and the total number
    of matching records.

    With include_details the patient's and provider's names and the provider's specialty
    come from the same query; nothing is read per row.

    The page and the total run as two statements in one read-only READ COMMITTED
    transaction, so each sees the data committed when it starts. A write committed
    between them can make the total differ from the rows shown.
    """
    conditions = []
    if patient_id is not None:
        conditions.append(APPOINTMENTS.c.patient_id == patient_id)
    if provider_id is not None:
        conditions.append(APPOINTMENTS.c.provider_id == provider_id)
    if status is not None:
        conditions.append(APPOINTMENTS.c.status == status)
    if starts_from is not None:
        conditions.append(APPOINTMENTS.c.starts_at >= starts_from)
    if starts_before is not None:
        conditions.append(APPOINTMENTS.c.starts_at < starts_before)

    columns = list(APPOINTMENTS.c)
    source = APPOINTMENTS
    if include_details:
        columns += [
            func.concat(PATIENT_NAMES.c.first_name, " ", PATIENT_NAMES.c.last_name).label(
                "patient_name"
            ),
            func.concat(PROVIDER_NAMES.c.first_name, " ", PROVIDER_NAMES.c.last_name).label(
                "provider_name"
            ),
            PROVIDER_NAMES.c.specialty.label("provider_specialty"),
        ]
        source = APPOINTMENTS.join(
            PATIENT_NAMES, PATIENT_NAMES.c.id == APPOINTMENTS.c.patient_id
        ).join(PROVIDER_NAMES, PROVIDER_NAMES.c.id == APPOINTMENTS.c.provider_id)

    query = (
        select(*columns)
        .select_from(source)
        .where(*conditions)
        .order_by(APPOINTMENTS.c.starts_at, APPOINTMENTS.c.id)
    )
    count = select(func.count()).select_from(APPOINTMENTS).where(*conditions)

    with read_only_connection() as conn:
        if limit is None:
            rows = conn.execute(query).mappings().all()
            total = len(rows)
        else:
            rows = conn.execute(query.limit(limit).offset(offset)).mappings().all()
            total = conn.execute(count).scalar_one()

    return [dict(row) for row in rows], total


def get_appointment_by_id(appointment_id: int) -> dict | None:
    """The appointment with this id, or None."""
    query = select(APPOINTMENTS).where(APPOINTMENTS.c.id == bindparam("appointment_id"))

    with read_only_connection() as conn:
        row = conn.execute(query, {"appointment_id": appointment_id}).mappings().one_or_none()

    return dict(row) if row is not None else None


def update_appointment(
    appointment_id: int,
    appointment: AppointmentUpdate,
    actor_id: int | None = None,
) -> dict | None:
    """
    Replace the times, status and reason (an omitted reason becomes NULL, as before).
    Returns None if the appointment does not exist.

    The row is locked, then compared, then written in one transaction:

    - When every field already holds the requested value, nothing is written, the version
      does not change and no audit event is recorded (an idempotent repeat, accepted
      whatever version the caller sent and whatever the status).
    - Otherwise the caller's version must be the current one, or AppointmentConflict
      (VERSION_CONFLICT) is raised before anything is written.
    - Only a scheduled appointment can change: scheduled -> scheduled (times or reason),
      completed or cancelled. A completed or cancelled appointment is terminal, so any
      change raises AppointmentConflict (STATE_CONFLICT).
    - A write increments the version by one and records one audit event.
    """
    fields = {
        "starts_at": appointment.starts_at,
        "ends_at": appointment.ends_at,
        "status": appointment.status,
        "reason": appointment.reason,
    }
    locked = select(APPOINTMENTS).where(APPOINTMENTS.c.id == appointment_id).with_for_update()
    statement = (
        update(APPOINTMENTS)
        .where(
            APPOINTMENTS.c.id == appointment_id,
            APPOINTMENTS.c.version == appointment.version,
        )
        .values(**fields, version=APPOINTMENTS.c.version + 1)
        .returning(*APPOINTMENTS.c)
    )

    with write_transaction() as conn:
        current = conn.execute(locked).mappings().one_or_none()

        if current is None:
            return None

        if all(current[name] == value for name, value in fields.items()):
            return dict(current)

        # The state is checked before the version: a stale form for a cancelled or
        # completed appointment is told the more useful thing (it cannot change at all).
        if current["status"] != "scheduled":
            raise _terminal(current["status"], "changed")

        if current["version"] != appointment.version:
            raise _stale()

        row = conn.execute(statement).mappings().one()  # compare-and-set under the row lock
        _audit(conn, "appointment.update", appointment_id, actor_id)

    return dict(row)


def cancel_appointment(
    appointment_id: int,
    actor_id: int | None = None,
    expected_version: int | None = None,
) -> dict | None:
    """
    Set the status to 'cancelled' and increment the version; nothing else changes.
    Returns None if the appointment does not exist.

    Cancelling an already cancelled appointment is an idempotent no-op: it returns the
    appointment unchanged, whatever `expected_version` says, with no version bump and no
    audit event. A completed appointment cannot be cancelled (AppointmentConflict,
    STATE_CONFLICT). When `expected_version` is given and is not the current version,
    AppointmentConflict (VERSION_CONFLICT) is raised and nothing changes; without it the
    cancellation applies to whatever scheduled state is current (cancelling is safe to
    repeat and never loses information).
    """
    locked = select(APPOINTMENTS).where(APPOINTMENTS.c.id == appointment_id).with_for_update()
    statement = (
        update(APPOINTMENTS)
        .where(APPOINTMENTS.c.id == appointment_id)
        .values(status="cancelled", version=APPOINTMENTS.c.version + 1)
        .returning(*APPOINTMENTS.c)
    )

    with write_transaction() as conn:
        current = conn.execute(locked).mappings().one_or_none()

        if current is None:
            return None

        if current["status"] == "cancelled":
            return dict(current)

        if current["status"] != "scheduled":
            raise _terminal(current["status"], "cancelled")

        if expected_version is not None and current["version"] != expected_version:
            raise _stale()

        row = conn.execute(statement).mappings().one()
        _audit(conn, "appointment.cancel", appointment_id, actor_id)

    return dict(row)
