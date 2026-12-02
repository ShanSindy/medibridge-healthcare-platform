"""
HL7 message tracking: one row per (sending application, sending facility, message control
ID), recorded in the same transaction as the patient change it belongs to.
"""

from sqlalchemy import bindparam, column, select, table
from sqlalchemy.dialects.postgresql import insert

from db_engine import read_only_connection

# Untyped, so values go to and come back from psycopg as before.
HL7_MESSAGES = table(
    "hl7_messages",
    column("id"),
    column("sending_application"),
    column("sending_facility"),
    column("message_control_id"),
    column("message_type"),
    column("status"),
)
_SOURCE_AND_CONTROL_ID = ("sending_application", "sending_facility", "message_control_id")


def get_processed_hl7_message(metadata: dict) -> dict | None:
    """
    Look up a previously processed HL7 message using
    its sending application, facility, and control ID.
    """
    messages = HL7_MESSAGES.c
    query = select(messages.id, messages.message_type, messages.status).where(
        *(messages[name] == bindparam(name) for name in _SOURCE_AND_CONTROL_ID),
        messages.status == "processed",
    )

    with read_only_connection() as conn:
        row = conn.execute(query, {name: metadata[name] for name in _SOURCE_AND_CONTROL_ID}).first()

    if row is None:
        return None

    return {
        "id": row[0],
        "message_type": row[1],
        "status": row[2],
    }


def record_hl7_message(conn, metadata: dict) -> bool:
    """
    Record an HL7 message on the caller's connection, inside its transaction
    (db_engine.write_transaction()).

    Returns True if a new message was inserted.
    Returns False if the sender/control ID already exists. If another transaction has
    inserted it but not yet committed, this waits for that transaction to end.

    The caller controls the transaction.
    """
    statement = (
        insert(HL7_MESSAGES)
        .values(
            {
                **{name: metadata[name] for name in (*_SOURCE_AND_CONTROL_ID, "message_type")},
                "status": "processed",
            }
        )
        .on_conflict_do_nothing(index_elements=list(_SOURCE_AND_CONTROL_ID))
        .returning(HL7_MESSAGES.c.id)
    )

    return conn.execute(statement).first() is not None
