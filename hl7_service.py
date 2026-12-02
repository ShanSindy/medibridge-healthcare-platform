from sqlalchemy import bindparam, insert, select, update
from sqlalchemy import exc as sa_exc

from database import PATIENT_IDENTIFIERS
from db_engine import write_transaction
from db_errors import sqlstate, violated_constraint
from hl7_parser import (
    extract_hl7_message_metadata,
    parse_hl7_message,
    process_hl7_adt_message,
)
from hl7_tracking import record_hl7_message
from patient_service import PATIENTS

HL7_MRN_SYSTEM = "https://medibridge.example.org/mrn"

# UNIQUE (system, value) on patient_identifiers: one patient per MRN in this system.
PATIENT_IDENTIFIER_CONSTRAINT = "unique_patient_identifier"
UNIQUE_VIOLATION = "23505"


def register_patient_from_hl7(message: str) -> dict:
    """
    Register a patient from an HL7 ADT^A04 message.

    Patient creation, MRN insertion, and message tracking occur in one
    db_engine.write_transaction(), committed before this returns.
    """
    segments = parse_hl7_message(message)

    if segments["MSH"][0][8] != "ADT^A04":
        raise ValueError("Patient registration requires an ADT^A04 message.")

    patient = process_hl7_adt_message(message)
    metadata = extract_hl7_message_metadata(segments)

    # The duplicate and already_exists results also commit: an already_exists message
    # stays recorded, so a replay of it is a duplicate.
    with write_transaction() as conn:
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return {
                "status": "duplicate",
                "mrn": patient["mrn"],
                "message_control_id": metadata["message_control_id"],
            }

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

    return {"status": "created", "patient_id": patient_id, "mrn": patient["mrn"]}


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
        insert(PATIENTS).values(_demographics(patient)).returning(PATIENTS.c.id)
    ).scalar_one()

    conn.execute(
        insert(PATIENT_IDENTIFIERS).values(
            patient_id=patient_id, system=HL7_MRN_SYSTEM, value=patient["mrn"]
        )
    )

    return patient_id


def _demographics(patient: dict) -> dict:
    return {name: patient[name] for name in ("first_name", "last_name", "date_of_birth", "gender")}


def update_patient_from_hl7(message: str) -> dict:
    """
    Update an existing patient from an HL7 ADT^A08 message.

    Message tracking and the patient update occur in one
    db_engine.write_transaction(), committed before this returns. An unknown MRN raises
    ValueError and rolls back the tracking row, so the message can be sent again.
    """
    segments = parse_hl7_message(message)

    if segments["MSH"][0][8] != "ADT^A08":
        raise ValueError("Patient updates require an ADT^A08 message.")

    patient = process_hl7_adt_message(message)
    metadata = extract_hl7_message_metadata(segments)

    identifiers = PATIENT_IDENTIFIERS.c
    statement = (
        update(PATIENTS)
        .values(_demographics(patient))
        .where(
            identifiers.patient_id == PATIENTS.c.id,
            identifiers.system == HL7_MRN_SYSTEM,
            identifiers.value == patient["mrn"],
        )
        .returning(PATIENTS.c.id)
    )

    with write_transaction() as conn:
        # Record the message before modifying patient data.
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return {
                "status": "duplicate",
                "mrn": patient["mrn"],
                "message_control_id": metadata["message_control_id"],
            }

        # Update the patient identified by the MRN (UPDATE ... FROM patient_identifiers).
        updated = conn.execute(statement).first()

        if updated is None:
            raise ValueError("Cannot update patient: MRN not found.")

        patient_id = updated[0]

    return {"status": "updated", "patient_id": patient_id, "mrn": patient["mrn"]}
