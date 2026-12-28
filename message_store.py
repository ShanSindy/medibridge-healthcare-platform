"""
Durable record of the HL7 messages received, and what became of each.

Lifecycle of one row (one account, sender, control ID and content):

    received ──> processed     the patient change committed with this status; final
             ├─> rejected      invalid, unsupported or not allowed; sending it unchanged
             │                 succeeds only if what it depended on has changed
             ├─> quarantined   needs a person: identity reconciliation, a reused control
             │                 ID or a held older update
             └─> failed        processing did not complete; the sender may send it again

`received` is committed before processing starts, so it is not a claim of success: a row left in
it means processing is running or was interrupted. A redelivery counts on the same row and puts it
back to `received`, unless it is `processed`. These records are metadata; `hl7_payloads` keeps
the payload apart from them, for a limited time, and nothing replays it. Failures before
authentication, over the size limit, or while the database cannot be written leave no row.
"""

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import case, column, delete, func, insert, select, table, update
from sqlalchemy.dialects.postgresql import insert as upsert

import event_order
import hl7_payloads
import intake_limits
import metrics
from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from hl7_parser import (
    MESSAGE_TYPES,
    HL7RejectionError,
    extract_hl7_message_metadata,
    message_digest,
    parse_hl7_message,
)
from identity_service import INTERFACES

MESSAGES = table(
    "hl7_inbound_messages",
    column("id"),
    column("correlation_id"),
    column("user_id"),
    column("interface_id"),
    column("sending_application"),
    column("sending_facility"),
    column("message_control_id"),
    column("message_type"),
    column("payload_sha256"),
    column("payload_bytes"),
    column("first_message_time"),
    column("status"),
    column("error_code"),
    column("attempt_count"),
    column("first_received_at"),
    column("last_received_at"),
)
ATTEMPTS = table(
    "hl7_inbound_attempts",
    column("id"),
    column("message_id"),
    column("outcome"),
    column("error_code"),
    column("attempted_at"),
)

STATUSES = ("received", "processed", "rejected", "quarantined", "failed")
_KEY = (
    "user_id",
    "sending_application",
    "sending_facility",
    "message_control_id",
    "payload_sha256",
)
_SENDER_FIELDS = ("sending_application", "sending_facility", "message_control_id")
# Attempt rows kept per message; attempt_count keeps counting beyond it.
MAX_ATTEMPT_ROWS = 20
# Rejected records kept per account: a sender of invalid messages cannot grow the store.
MAX_REJECTED_PER_ACCOUNT = 1000
# Records deleted per purge transaction, so a large purge stays within the statement timeout.
PURGE_BATCH = 5000
MAX_PURGE_DAYS = 36500
RESOLVED_STATUSES = ("processed", "rejected")
UNRESOLVED_STATUSES = ("received", "quarantined", "failed")
LOGGER = logging.getLogger("medibridge.hl7")


def _description(raw: str | None, body: bytes) -> dict:
    """What can safely be said about a message, whether or not it can be parsed."""
    described = dict.fromkeys((*_SENDER_FIELDS, "message_type"), "")
    described["payload_sha256"] = hashlib.sha256(body).hexdigest()
    described["payload_bytes"] = len(body)
    described["first_message_time"] = ""
    if raw is None:
        return described
    try:
        try:
            segments = parse_hl7_message(raw)
        except HL7RejectionError as exc:
            segments = exc.segments
        else:
            described["payload_sha256"] = message_digest(raw)
        metadata = extract_hl7_message_metadata(segments)
    except ValueError:
        return described
    described.update({name: metadata[name] for name in _SENDER_FIELDS})
    described["first_message_time"] = event_order.comparable(segments["MSH"][0][6])
    if metadata["message_type"] in MESSAGE_TYPES.values():
        described["message_type"] = metadata["message_type"]
    return described


def receive(user_id: int, raw: str | None, body: bytes) -> int:
    """
    Commits the receipt of a message from an authenticated account and returns its record id.
    `raw` is None when the body could not be decoded.
    """
    values = {"user_id": user_id, **_description(raw, body)}
    interfaces = INTERFACES.c
    with write_transaction() as conn:
        sender = conn.execute(
            select(interfaces.id, interfaces.is_active).where(
                interfaces.sending_application == values["sending_application"],
                interfaces.sending_facility == values["sending_facility"],
                interfaces.user_id == user_id,
            )
        ).first()
        values["interface_id"] = None if sender is None else sender.id
        statement = upsert(MESSAGES).values(correlation_id=uuid4(), **values)
        done = MESSAGES.c.status == "processed"
        statement = statement.on_conflict_do_update(
            index_elements=list(_KEY),
            set_={
                # This delivery has no outcome yet; the attempt rows keep the earlier ones.
                "status": case((done, MESSAGES.c.status), else_="received"),
                "error_code": case((done, MESSAGES.c.error_code), else_=None),
                "attempt_count": MESSAGES.c.attempt_count + 1,
                "last_received_at": func.current_timestamp(),
                "interface_id": statement.excluded.interface_id,
                # The first time seen stays; a record from before it was kept takes this one.
                "first_message_time": func.coalesce(
                    MESSAGES.c.first_message_time, statement.excluded.first_message_time
                ),
            },
        ).returning(MESSAGES.c.id, MESSAGES.c.attempt_count)
        message_id, attempt = conn.execute(statement).one()
        if attempt == 1:
            _refuse_a_backlog(conn, user_id, message_id)
        # Only for a sender this account may speak for, and only the first time.
        if attempt == 1 and sender is not None and sender.is_active:
            hl7_payloads.keep(conn, message_id, user_id, body)
    metrics.received()
    hl7_payloads.expire_some()
    return message_id


def _refuse_a_backlog(conn, user_id: int, message_id: int) -> None:
    """Raising rolls the new record back, so a refused message stores nothing."""
    limit = intake_limits.setting("HL7_UNRESOLVED_LIMIT")
    unresolved = (
        select(MESSAGES.c.id)
        .where(
            MESSAGES.c.user_id == user_id,
            # Named, not excluded: the status index then skips the processed history.
            MESSAGES.c.status.in_(UNRESOLVED_STATUSES),
            MESSAGES.c.id != message_id,
        )
        .limit(limit)
    )
    if conn.execute(select(func.count()).select_from(unresolved.subquery())).scalar_one() >= limit:
        raise intake_limits.Backlogged()


def first_message_time(conn, message_id: int) -> str | None:
    """MSH-7 of the record's first delivery; None if it was recorded before that was kept."""
    return conn.execute(
        select(MESSAGES.c.first_message_time).where(MESSAGES.c.id == message_id)
    ).scalar_one_or_none()


def mark(conn, message_id: int, status: str, error_code: str | None = None) -> None:
    """
    Records the outcome of this delivery on the caller's transaction. `processed` is final: a
    later refused delivery of the same content is kept as an attempt only.
    """
    messages = MESSAGES.c
    found = conn.execute(
        select(messages.status).where(messages.id == message_id).with_for_update()
    ).first()
    if found is None:
        # Removed meanwhile by the cap or a purge: the message's own outcome still stands.
        return
    # A processed message keeps its payload whatever a later delivery of it meets.
    if found.status != "processed":
        if error_code == "source_not_authorized":
            # The account may not speak for this sender: nothing of its message is worth keeping.
            hl7_payloads.discard(conn, message_id)
        else:
            hl7_payloads.settle(conn, message_id, status)
    statement = update(MESSAGES).where(messages.id == message_id)
    if status != "processed":
        statement = statement.where(messages.status != "processed")
    conn.execute(statement.values(status=status, error_code=error_code))
    attempts = conn.execute(
        select(func.count()).select_from(ATTEMPTS).where(ATTEMPTS.c.message_id == message_id)
    ).scalar_one()
    if attempts < MAX_ATTEMPT_ROWS:
        conn.execute(
            insert(ATTEMPTS).values(message_id=message_id, outcome=status, error_code=error_code)
        )


def _drop_old_rejections(user_id: int) -> None:
    """
    Removes the rejected records refused longest ago beyond the cap, in a transaction of its
    own. Rows someone else holds are left for the next time, so evictions cannot deadlock.
    """
    messages = MESSAGES.c
    refused = (messages.user_id == user_id, messages.status == "rejected")
    with write_transaction() as conn:
        excess = conn.execute(
            select(messages.id)
            .where(*refused)
            .order_by(messages.last_received_at.desc(), messages.id.desc())
            .offset(MAX_REJECTED_PER_ACCOUNT)
        ).scalars()
        unused = (
            select(messages.id)
            .where(messages.id.in_(list(excess)), *refused)
            .with_for_update(skip_locked=True)
        )
        conn.execute(delete(MESSAGES).where(messages.id.in_(unused)))


def record_outcome(
    message_id: int | None,
    user_id: int,
    raw: str | None,
    body: bytes,
    status: str,
    error_code: str,
) -> None:
    """
    Records an unsuccessful delivery in its own transaction, after the message's own rolled
    back. Best effort: the sender's answer does not depend on it, and a failure here (the
    database is down) is logged by class only.
    """
    try:
        if message_id is None:
            message_id = receive(user_id, raw, body)
        with write_transaction() as conn:
            mark(conn, message_id, status, error_code)
        if status == "rejected":
            _drop_old_rejections(user_id)
    except Exception as exc:  # the answer already decided must still be sent
        LOGGER.warning("could not record an HL7 message outcome: %s", type(exc).__name__)


def list_messages(limit: int, offset: int, status: str | None = None) -> list[dict]:
    """Newest first. No control ID or digest; of the message, only the sender fields and type."""
    messages = MESSAGES.c
    names = (
        "id",
        "correlation_id",
        "interface_id",
        "sending_application",
        "sending_facility",
        "message_type",
        "payload_bytes",
        "status",
        "error_code",
        "attempt_count",
        "first_received_at",
        "last_received_at",
    )
    query = (
        select(*(messages[name] for name in names))
        .order_by(messages.id.desc())
        .limit(limit)
        .offset(offset)
    )
    if status is not None:
        query = query.where(messages.status == status)
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def get_message(message_id: int) -> dict | None:
    """One record with its control ID and attempt history."""
    messages, attempts = MESSAGES.c, ATTEMPTS.c
    hidden = ("user_id", "payload_sha256", "first_message_time")
    columns = [messages[c.name] for c in MESSAGES.columns if c.name not in hidden]
    with read_only_connection() as conn:
        row = conn.execute(select(*columns).where(messages.id == message_id)).mappings().first()
        if row is None:
            return None
        history = conn.execute(
            select(attempts.outcome, attempts.error_code, attempts.attempted_at)
            .where(attempts.message_id == message_id)
            .order_by(attempts.id)
        ).mappings()
        return dict(row) | {"attempts": [dict(item) for item in history]}


def purge(
    older_than_days: int,
    *,
    include_unresolved: bool = False,
    sender: tuple[str, str] | None = None,
) -> int:
    """
    Deletes processed and rejected records last received more than this many days ago, and
    with include_unresolved also those still received, quarantined or failed. Duplicate
    detection does not use them, so deleting them changes nothing about how a message is
    processed. Each batch commits with its own audit event.

    `sender` (sending application and facility) limits it to one sender's records, and only then
    may older_than_days be 0, to clear a backlog at once.
    """
    least = 1 if sender is None else 0
    if not least <= older_than_days <= MAX_PURGE_DAYS:
        days = "at least one day" if least else "no fewer than 0 days"
        raise ValueError(f"Keep {days} and at most {MAX_PURGE_DAYS}.")
    messages = MESSAGES.c
    old = [messages.last_received_at < datetime.now(UTC) - timedelta(days=older_than_days)]
    if not include_unresolved:
        old.append(messages.status.in_(RESOLVED_STATUSES))
    if sender is not None:
        old.append(messages.sending_application == sender[0])
        old.append(messages.sending_facility == sender[1])
    batch = select(messages.id).where(*old).limit(PURGE_BATCH).with_for_update(skip_locked=True)
    total = 0
    while True:
        with write_transaction() as conn:
            removed = conn.execute(delete(MESSAGES).where(messages.id.in_(batch))).rowcount
            if removed:
                log_audit_event(
                    action="hl7.inbound_purge",
                    resource_type="hl7_message",
                    outcome="success",
                    details={"source": "operator", "removed": removed},
                    connection=conn,
                )
        total += removed
        if removed < PURGE_BATCH:
            return total
