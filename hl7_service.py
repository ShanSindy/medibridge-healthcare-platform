from contextlib import contextmanager

from sqlalchemy import exc as sa_exc
from sqlalchemy import insert, select, update

import event_order
import interface_credentials
import message_store
from audit import log_audit_event
from database import PATIENT_IDENTIFIERS
from db_engine import write_transaction
from db_errors import sqlstate, violated_constraint
from hl7_parser import (
    extract_assigning_authority,
    extract_earlier_mrn_forms,
    extract_hl7_message_metadata,
    message_digest,
    parse_hl7_message,
    process_hl7_adt_message,
)
from hl7_tracking import conflicting_message_id, record_hl7_message
from identity_service import (
    PATIENT_IDENTIFIER_CONSTRAINT,
    UNIQUE_VIOLATION,
    ReconciliationRequired,
    SourceNotAuthorized,
    patient_id_for_mrn,
    require_legacy_review,
    resolve_source,
)
from patient_service import PATIENTS


class UnknownPatient(ValueError):
    """An update for an MRN nobody holds in the sender's namespace."""


def register_patient_from_hl7(
    message: str,
    actor_id: int | None = None,
    inbound_id: int | None = None,
    credential: dict | None = None,
) -> dict:
    """
    Register a patient from an HL7 ADT^A04 message.

    Patient creation, MRN insertion, message tracking and the patient.create audit event occur
    in one db_engine.write_transaction(), committed before this returns. Duplicate and
    already_exists results record no audit event. actor_id is the authenticated submitter;
    inbound_id is the message store record, whose status commits with this transaction.
    """
    segments = parse_hl7_message(message)

    if segments["MSH"][0][8] != "ADT^A04":
        raise ValueError("Patient registration requires an ADT^A04 message.")

    patient = process_hl7_adt_message(message)
    metadata = extract_hl7_message_metadata(segments)
    metadata["payload_sha256"] = message_digest(message)
    authority = extract_assigning_authority(segments)
    earlier = extract_earlier_mrn_forms(segments)

    # The duplicate and already_exists results also commit: an already_exists message
    # stays recorded, so a replay of it is a duplicate. A refused source or an identity
    # that needs reconciliation rolls back, so the same message can be sent again.
    with _refusals_audited(metadata, actor_id), write_transaction() as conn:
        source = _source(conn, metadata, authority, actor_id, credential)
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return _resent(conn, metadata, patient["mrn"], actor_id, inbound_id)

        sent = _sent(conn, segments, inbound_id)
        lookup = (conn, source.system, patient["mrn"], earlier)
        _confirm_time(conn, source, lookup, _demographics(patient), sent)
        existing_id = patient_id_for_mrn(*lookup)

        if existing_id is not None:
            _settle(conn, inbound_id, "processed", "already_exists")
            return _already_exists(existing_id, patient["mrn"])

        require_legacy_review(conn, source)
        # A record with no time would let an older update of any age apply to it.
        if source.ordered_updates and sent is None:
            raise event_order.StaleUpdate()

        try:
            # Savepoint: if a concurrent registration commits the same MRN first,
            # only the patient and identifier inserts are undone; the message
            # tracking row and the surrounding transaction stay usable.
            with conn.begin_nested():
                patient_id = _insert_patient_with_mrn(conn, patient, source.system)
                if sent is not None:
                    event_order.record(conn, source.interface_id, patient_id, sent)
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
            # The winner may carry an earlier time than this message.
            _confirm_time(conn, source, lookup, _demographics(patient), sent)
            existing_id = patient_id_for_mrn(*lookup)
            if existing_id is None:
                raise
            _settle(conn, inbound_id, "processed", "already_exists")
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
        _settle(conn, inbound_id, "processed")

    return {"status": "created", "patient_id": patient_id, "mrn": patient["mrn"]}


def _sent(conn, segments: dict, inbound_id: int | None):
    """The time to order this message by: the one it carried when first received."""
    first = None
    if inbound_id is not None:
        first = message_store.first_message_time(conn, inbound_id)
    return event_order.message_time(segments["MSH"][0][6] if first is None else first)


def _confirm_time(conn, source, lookup: tuple, demographics: dict, sent) -> None:
    """
    A registration repeating what the record already holds moves its time forward. The patient
    is locked before the identifier, as for an update.
    """
    patient_id = patient_id_for_mrn(*lookup, lock=False)
    if patient_id is None or sent is None:
        return
    current = (
        conn.execute(select(PATIENTS).where(PATIENTS.c.id == patient_id).with_for_update())
        .mappings()
        .first()
    )
    if current is not None and _same_demographics(current, demographics):
        event_order.record(conn, source.interface_id, patient_id, sent)


def _source(conn, metadata, authority, actor_id, credential: dict | None):
    if credential is None:
        return resolve_source(conn, metadata, authority, actor_id)
    source = resolve_source(conn, metadata, authority, actor_id, credential["interface_id"])
    interface_credentials.confirm(conn, credential)
    return source


@contextmanager
def _refusals_audited(metadata: dict, actor_id: int | None):
    """
    Records an identity refusal. The message's transaction has rolled back by then, so the
    event is written in its own. The sender fields and the MRN are not put in the event.
    """
    details = {"source": "hl7", "message_type": metadata["message_type"]}
    try:
        yield
    except SourceNotAuthorized:
        log_audit_event(
            action="hl7.source_refused",
            resource_type="hl7_message",
            outcome="failure",
            user_id=actor_id,
            details=details,
        )
        raise
    except event_order.StaleUpdate as exc:
        log_audit_event(
            action="hl7.update_held",
            resource_type="patient",
            resource_id=None if exc.patient_id is None else str(exc.patient_id),
            outcome="failure",
            user_id=actor_id,
            details=details,
        )
        raise
    except ReconciliationRequired as exc:
        log_audit_event(
            # No patient: the sender is held, not one MRN matched.
            action="hl7.sender_held" if exc.patient_id is None else "hl7.reconciliation_required",
            resource_type="patient",
            resource_id=None if exc.patient_id is None else str(exc.patient_id),
            outcome="failure",
            user_id=actor_id,
            details=details,
        )
        raise


def _settle(conn, inbound_id: int | None, status: str, error_code: str | None = None) -> None:
    if inbound_id is not None:
        message_store.mark(conn, inbound_id, status, error_code)


def _resent(conn, metadata: dict, mrn: str, actor_id: int | None, inbound_id: int | None) -> dict:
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

    if status == "conflict":
        _settle(conn, inbound_id, "quarantined", "control_id_conflict")
    else:
        _settle(conn, inbound_id, "processed", "duplicate")

    return {"status": status, "mrn": mrn, "message_control_id": metadata["message_control_id"]}


def _already_exists(patient_id: int, mrn: str) -> dict:
    return {"status": "already_exists", "patient_id": patient_id, "mrn": mrn}


def _insert_patient_with_mrn(conn, patient: dict, system: str) -> int:
    patient_id = conn.execute(
        insert(PATIENTS)
        .values({"gender": "unknown", **_demographics(patient)})
        .returning(PATIENTS.c.id)
    ).scalar_one()

    conn.execute(
        insert(PATIENT_IDENTIFIERS).values(
            patient_id=patient_id, system=system, value=patient["mrn"]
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


def update_patient_from_hl7(
    message: str,
    actor_id: int | None = None,
    inbound_id: int | None = None,
    credential: dict | None = None,
) -> dict:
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
    authority = extract_assigning_authority(segments)
    earlier = extract_earlier_mrn_forms(segments)

    with _refusals_audited(metadata, actor_id), write_transaction() as conn:
        source = _source(conn, metadata, authority, actor_id, credential)
        # Record the message before modifying patient data.
        is_new_message = record_hl7_message(conn, metadata)

        if not is_new_message:
            return _resent(conn, metadata, patient["mrn"], actor_id, inbound_id)

        # The patient row is locked before the identifier: deleting a patient locks in that
        # order, and the other order can deadlock with it.
        lookup = (conn, source.system, patient["mrn"], earlier)
        patient_id = patient_id_for_mrn(*lookup, lock=False)
        current = None
        if patient_id is not None:
            current = (
                conn.execute(select(PATIENTS).where(PATIENTS.c.id == patient_id).with_for_update())
                .mappings()
                .first()
            )
        # Read again under the patient lock: it may have been deleted or reconciled meanwhile.
        if current is None or patient_id_for_mrn(*lookup) != patient_id:
            require_legacy_review(conn, source)
            raise UnknownPatient("Cannot update patient: MRN not found.")

        changes = not _same_demographics(current, demographics)
        sent = _sent(conn, segments, inbound_id)
        if source.ordered_updates:
            event_order.check_update(conn, source.interface_id, patient_id, sent, changes)
        elif sent is not None:
            event_order.record(conn, source.interface_id, patient_id, sent)
        if changes:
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
        _settle(conn, inbound_id, "processed")

    return {"status": "updated", "patient_id": patient_id, "mrn": patient["mrn"]}
