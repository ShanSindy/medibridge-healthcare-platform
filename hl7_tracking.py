"""
HL7 message tracking: one row per (sending application, sending facility, message control
ID), recorded in the same transaction as the patient change it belongs to.
"""

from datetime import UTC, datetime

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
    column("received_at"),
    column("payload_sha256"),
)
_SOURCE_AND_CONTROL_ID = ("sending_application", "sending_facility", "message_control_id")


_MAX_LIMIT = 100
_MAX_OFFSET = 9223372036854775807  # BIGINT maximum
# API policy (100 characters), not a schema constraint: the sender columns are unbounded TEXT.
_MAX_SENDER_LENGTH = 100
_MESSAGE_TYPES = frozenset({"ADT^A04", "ADT^A08"})


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _sender(name: str, value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= _MAX_SENDER_LENGTH:
        raise ValueError(f"{name} must be a string of 1 to {_MAX_SENDER_LENGTH} characters")
    return value


def _utc(name: str, value) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError(f"{name} is out of range") from None


def list_hl7_messages(
    limit: int = 50,
    offset: int = 0,
    *,
    sending_application: str | None = None,
    sending_facility: str | None = None,
    message_type: str | None = None,
    received_from: datetime | None = None,
    received_to: datetime | None = None,
) -> dict:
    """
    One page of HL7 message activity, newest first (received_at DESC, id DESC).

    Filters are optional, exact-match and AND-combined; received_from/received_to bound
    received_at as the half-open interval [received_from, received_to). Invalid values
    raise ValueError. Items carry no message control ID and no patient data. The sender
    fields are externally supplied metadata: they appear only in the returned items.
    """
    if not _is_int(limit) or not 1 <= limit <= _MAX_LIMIT:
        raise ValueError(f"limit must be an integer between 1 and {_MAX_LIMIT}")
    if not _is_int(offset) or not 0 <= offset <= _MAX_OFFSET:
        raise ValueError(f"offset must be an integer between 0 and {_MAX_OFFSET}")

    messages = HL7_MESSAGES.c
    conditions = []
    if sending_application is not None:
        conditions.append(
            messages.sending_application == _sender("sending_application", sending_application)
        )
    if sending_facility is not None:
        conditions.append(
            messages.sending_facility == _sender("sending_facility", sending_facility)
        )
    if message_type is not None:
        if not isinstance(message_type, str) or message_type not in _MESSAGE_TYPES:
            raise ValueError("message_type must be one of: ADT^A04, ADT^A08")
        conditions.append(messages.message_type == message_type)

    start = _utc("received_from", received_from) if received_from is not None else None
    end = _utc("received_to", received_to) if received_to is not None else None
    if start is not None and end is not None and start >= end:
        raise ValueError("received_from must be earlier than received_to")
    if start is not None:
        conditions.append(messages.received_at >= start)
    if end is not None:
        conditions.append(messages.received_at < end)

    query = (
        select(
            messages.id,
            messages.sending_application,
            messages.sending_facility,
            messages.message_type,
            messages.status,
            messages.received_at,
        )
        .where(*conditions)
        .order_by(messages.received_at.desc(), messages.id.desc())
        .limit(limit)
        .offset(offset)
    )

    with read_only_connection() as conn:
        rows = conn.execute(query).all()
        items = [
            {
                "id": row[0],
                "sending_application": row[1],
                "sending_facility": row[2],
                "message_type": row[3],
                "status": row[4],
                "received_at": row[5],
            }
            for row in rows
        ]

    return {"limit": limit, "offset": offset, "items": items}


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


def conflicting_message_id(conn, metadata: dict) -> int | None:
    """
    For a message record_hl7_message() did not insert: the id of the recorded message if
    its content differs from this one, else None. A record without a digest (recorded
    before revision 0004) cannot be compared and is not a conflict.
    """
    messages = HL7_MESSAGES.c
    query = select(messages.id, messages.payload_sha256).where(
        *(messages[name] == bindparam(name) for name in _SOURCE_AND_CONTROL_ID)
    )
    row = conn.execute(query, {name: metadata[name] for name in _SOURCE_AND_CONTROL_ID}).one()
    if row[1] is None or row[1] == metadata["payload_sha256"]:
        return None
    return row[0]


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
                "payload_sha256": metadata.get("payload_sha256"),
            }
        )
        .on_conflict_do_nothing(index_elements=list(_SOURCE_AND_CONTROL_ID))
        .returning(HL7_MESSAGES.c.id)
    )

    return conn.execute(statement).first() is not None
