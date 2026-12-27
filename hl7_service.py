from sqlalchemy import bindparam, insert, select, update
from sqlalchemy import exc as sa_exc

from audit import log_audit_event
from database import PATIENT_IDENTIFIERS
from db_engine import write_transaction
from db_errors import sqlstate, violated_constraint
from hl7_parser import (
    extract_hl7_message_metadata,
    message_digest,
    parse_hl7_message,
    process_hl7_adt_message,
)
from hl7_tracking import conflicting_message_id, record_hl7_message
from patient_service import PATIENTS

HL7_MRN_SYSTEM = "https://medibridge.example.org/mrn"

# UNIQUE (system, value) on patient_identifiers: one patient per MRN in this system.
PATIENT_IDENTIFIER_CONSTRAINT = "unique_patient_identifier"
UNIQUE_VIOLATION = "23505"


def register_patient_from_hl7(message: str, actor_id: int | None = None) -> dict:
    """
    Register a patient from an HL7 ADT^A04 message.

    Patient creation, MRN insertion, message tracking and the patient.create audit event occur
    in one db_engine.write_transaction(), committed before this returns. Duplicate and
    already_exists results record no audit event. actor_id is the authenticated submitter.
    """
    segments = parse_hl7_message(message)

    if segments["MSH"][0][8] != "ADT^A04":
        raise ValueError("Patient registration requires an ADT^A04 message.")

    patient = process_hl7_adt_message(message)
    metadata = extract_hl7_message_metadata(segments)
    metadata["payload_sha256"] = message_digest(message)

    # The duplicate and already_exists results also commit: an already_exists message
    # stays recorded, so a replay of it is a duplicate.
    with write_transaction() as conn:
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return _resent(conn, metadata, patient["mrn"], actor_id)

        existing_id = _patient_id_for_mrn(conn, patient["mrn"])

        if existing_id is not None:
            return _already_exists(existing_id, patient["mrn"])

        try:
            # Savepoint: if a concurrent registration commits the same MRN first,
            # only the patient and identifier inserts are undone; the message
            # tracking row and the surrounding transaction stay usable.
            with conn.begin_nested():
                patient_id = _insert_patient_with_mrn(conn, patient)
        except sa_exc.IntegrityError as exc:
            if (
                sqlstate(exc) != UNIQUE_VIOLATION
                or violated_constraint(exc) != PATIENT_IDENTIFIER_CONSTRAINT
            ):
                raise
            # Assumes READ COMMITTED (PostgreSQL's default; not set anywhere by
            # MediBridge): this statement takes a new snapshot that includes the
            # committed winner. Under REPEATABLE READ or SERIALIZABLE the winner may
            # be invisible here, and the violation is then re-raised below.
            existing_id = _patient_id_for_mrn(conn, patient["mrn"])
            if existing_id is None:
                raise
            return _already_exists(existing_id, patient["mrn"])

        log_audit_event(
            action="patient.create",
            resource_type="patient",
            resource_id=str(patient_id),
            outcome="success",
            user_id=actor_id,
            details={"source": "hl7", "message_type": "ADT^A04"},
            connection=conn,
        )

    return {"status": "created", "patient_id": patient_id, "mrn": patient["mrn"]}


def _resent(conn, metadata: dict, mrn: str, actor_id: int | None) -> dict:
    """
    The result for a sender and control ID already recorded: "duplicate" when the content
    matches, otherwise "conflict", which changes no patient and records an audit event.
    """
    conflicting_id = conflicting_message_id(conn, metadata)
    status = "duplicate"

    if conflicting_id is not None:
        status = "conflict"
        log_audit_event(
            action="hl7.control_id_conflict",
            resource_type="hl7_message",
            resource_id=str(conflicting_id),
            outcome="failure",
            user_id=actor_id,
            details={"source": "hl7", "message_type": metadata["message_type"]},
            connection=conn,
        )

    return {"status": status, "mrn": mrn, "message_control_id": metadata["message_control_id"]}


def _patient_id_for_mrn(conn, mrn: str) -> int | None:
    identifiers = PATIENT_IDENTIFIERS.c
    query = select(identifiers.patient_id).where(
        identifiers.system == bindparam("system"), identifiers.value == bindparam("value")
    )
    row = conn.execute(query, {"system": HL7_MRN_SYSTEM, "value": mrn}).first()
    return row[0] if row else None


def _already_exists(patient_id: int, mrn: str) -> dict:
    return {"status": "already_exists", "patient_id": patient_id, "mrn": mrn}


def _insert_patient_with_mrn(conn, patient: dict) -> int:
    patient_id = conn.execute(
        insert(PATIENTS)
        .values({"gender": "unknown", **_demographics(patient)})
        .returning(PATIENTS.c.id)
    ).scalar_one()

    conn.execute(
        insert(PATIENT_IDENTIFIERS).values(
            patient_id=patient_id, system=HL7_MRN_SYSTEM, value=patient["mrn"]
        )
    )

    return patient_id


def _demographics(patient: dict) -> dict:
    """The values the message carries. A field the sender left empty (None) is omitted."""
    names = ("first_name", "last_name", "date_of_birth", "gender")
    return {name: patient[name] for name in names if patient[name] is not None}


def _same_demographics(current, demographics: dict) -> bool:
    """Whether the stored row already holds these values (date_of_birth is stored as a DATE)."""
    stored = {name: current[name] for name in demographics}
    stored["date_of_birth"] = stored["date_of_birth"].isoformat()
    return stored == demographics


def update_patient_from_hl7(message: str, actor_id: int | None = None) -> dict:
    """
    Update an existing patient from an HL7 ADT^A08 message.

    Message tracking, the patient update and the patient.update audit event occur in one
    db_engine.write_transaction(), committed before this returns. An unknown MRN raises
    ValueError and rolls back the tracking row, so the message can be sent again. When the
    stored demographics already match the message, the patient row is not written and no audit
    event is recorded; the result is still "updated". actor_id is the authenticated submitter.
    """
    segments = parse_hl7_message(message)

    if segments["MSH"][0][8] != "ADT^A08":
        raise ValueError("Patient updates require an ADT^A08 message.")

    patient = process_hl7_adt_message(message)
    metadata = extract_hl7_message_metadata(segments)
    metadata["payload_sha256"] = message_digest(message)
    demographics = _demographics(patient)

    with write_transaction() as conn:
        # Record the message before modifying patient data.
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return _resent(conn, metadata, patient["mrn"], actor_id)

        patient_id = _patient_id_for_mrn(conn, patient["mrn"])

        if patient_id is None:
            raise ValueError("Cannot update patient: MRN not found.")

        current = (
            conn.execute(select(PATIENTS).where(PATIENTS.c.id == patient_id).with_for_update())
            .mappings()
            .one()
        )

        if not _same_demographics(current, demographics):
            conn.execute(update(PATIENTS).where(PATIENTS.c.id == patient_id).values(demographics))
            log_audit_event(
                action="patient.update",
                resource_type="patient",
                resource_id=str(patient_id),
                outcome="success",
                user_id=actor_id,
                details={"source": "hl7", "message_type": "ADT^A08"},
                connection=conn,
            )

    return {"status": "updated", "patient_id": patient_id, "mrn": patient["mrn"]}
