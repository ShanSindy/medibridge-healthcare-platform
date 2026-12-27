"""
Restricted retention of the HL7 messages received, for synthetic data only.

A payload is kept beside its metadata record, in a table of its own, and only for an
authenticated message. No route returns it: an operator reads one with `hl7_sources.py`, which
audits the reason first. It is stored as received and is not encrypted by the application.

Deleting a payload never changes how a message is processed: duplicate detection and the
message record do not depend on it. Retention is a limit, not a promise that a payload can be
replayed: one may also be absent because a storage limit was reached.
"""

import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, column, delete, func, or_, select, table
from sqlalchemy.dialects.postgresql import insert as upsert

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from http_policy import ConfigurationError, environment_name

PAYLOADS = table("hl7_inbound_payloads", column("message_id"), column("body"), column("stored_at"))
MESSAGES = table(
    "hl7_inbound_messages",
    column("id"),
    column("user_id"),
    column("status"),
    column("payload_bytes"),
)
# Setting: (default outside production, lowest, highest). Production keeps nothing unless told to.
SETTINGS = {
    "HL7_PAYLOAD_DAYS": (30, 0, 90),
    "HL7_REJECTED_PAYLOAD_DAYS": (7, 0, 7),
    "HL7_PAYLOAD_STORAGE_MB": (256, 1, 10240),
    "HL7_PAYLOAD_ACCOUNT_MB": (64, 1, 10240),
}
_DAYS = ("HL7_PAYLOAD_DAYS", "HL7_REJECTED_PAYLOAD_DAYS")
# Expired payloads removed as each new message arrives; `purge_expired` removes the rest.
ARRIVAL_PURGE = 100
PURGE_BATCH = 1000
LOGGER = logging.getLogger("medibridge.hl7")


def setting(name: str, environ=None) -> int:
    environ = os.environ if environ is None else environ
    default, lowest, highest = SETTINGS[name]
    raw = (environ.get(name) or "").strip()
    if not raw:
        return 0 if name in _DAYS and environment_name(environ) == "production" else default
    if not raw.isascii() or not raw.isdigit() or not lowest <= int(raw) <= highest:
        raise ConfigurationError(f"{name} must be a whole number from {lowest} to {highest}")
    return int(raw)


def validate_settings(environ) -> None:
    for name in SETTINGS:
        setting(name, environ)


def keep(conn, message_id: int, user_id: int, body: bytes) -> None:
    """
    Stores the payload on the receipt's transaction, unless retention is off or a storage limit
    is reached. A redelivery keeps the first copy and its age.
    """
    if not setting("HL7_PAYLOAD_DAYS"):
        return
    size = MESSAGES.c.payload_bytes
    total, account = conn.execute(
        select(
            func.coalesce(func.sum(size), 0),
            func.coalesce(func.sum(size).filter(MESSAGES.c.user_id == user_id), 0),
        ).select_from(PAYLOADS.join(MESSAGES, MESSAGES.c.id == PAYLOADS.c.message_id))
    ).one()
    megabyte = 1024 * 1024
    if (
        total + len(body) > setting("HL7_PAYLOAD_STORAGE_MB") * megabyte
        or account + len(body) > setting("HL7_PAYLOAD_ACCOUNT_MB") * megabyte
    ):
        LOGGER.warning("payload not retained reason=storage_limit")
        return
    conn.execute(
        upsert(PAYLOADS)
        .values(message_id=message_id, body=body)
        .on_conflict_do_nothing(index_elements=["message_id"])
    )


def discard(conn, message_id: int) -> None:
    conn.execute(delete(PAYLOADS).where(PAYLOADS.c.message_id == message_id))


def _expired():
    """Older than its status allows. Rejected payloads are kept for less long."""
    now = datetime.now(UTC)
    accepted = setting("HL7_PAYLOAD_DAYS")
    rejected = min(accepted, setting("HL7_REJECTED_PAYLOAD_DAYS"))
    status, stored = MESSAGES.c.status, PAYLOADS.c.stored_at
    return or_(
        and_(status == "rejected", stored <= now - timedelta(days=rejected)),
        and_(status != "rejected", stored <= now - timedelta(days=accepted)),
    )


def _delete_expired(conn, limit: int) -> int:
    batch = (
        select(PAYLOADS.c.message_id)
        .join_from(PAYLOADS, MESSAGES, MESSAGES.c.id == PAYLOADS.c.message_id)
        .where(_expired())
        .limit(limit)
    )
    removed = conn.execute(delete(PAYLOADS).where(PAYLOADS.c.message_id.in_(batch))).rowcount
    if removed:
        log_audit_event(
            action="hl7.payload_expire",
            resource_type="hl7_message",
            outcome="success",
            details={"removed": removed},
            connection=conn,
        )
    return removed


def expire_some() -> None:
    """Best effort, in a transaction of its own: cleanup must not refuse a message."""
    try:
        with write_transaction() as conn:
            _delete_expired(conn, ARRIVAL_PURGE)
    except Exception as exc:
        LOGGER.warning("could not expire HL7 payloads: %s", type(exc).__name__)


def purge_expired() -> int:
    total = 0
    while True:
        with write_transaction() as conn:
            removed = _delete_expired(conn, PURGE_BATCH)
        total += removed
        if removed < PURGE_BATCH:
            return total


def _audit_access(conn, action: str, message_id: int, reason: str, outcome: str) -> None:
    log_audit_event(
        action=action,
        resource_type="hl7_message",
        outcome=outcome,
        resource_id=str(message_id),
        details={"source": "operator", "reason": reason},
        connection=conn,
    )


def _reason(reason: str) -> str:
    reason = reason.strip()
    if not 1 <= len(reason) <= 200:
        raise ValueError("Give a reason of 1 to 200 characters. Do not put patient data in it.")
    return reason


def read_payload(message_id: int, reason: str) -> bytes | None:
    """The payload if it is retained and unexpired. The access is committed to audit first."""
    reason = _reason(reason)
    query = (
        select(PAYLOADS.c.body)
        .join_from(PAYLOADS, MESSAGES, MESSAGES.c.id == PAYLOADS.c.message_id)
        .where(PAYLOADS.c.message_id == message_id, ~_expired())
    )
    with read_only_connection() as conn:
        body = conn.execute(query).scalar_one_or_none()
    with write_transaction() as conn:
        outcome = "failure" if body is None else "success"
        _audit_access(conn, "hl7.payload_read", message_id, reason, outcome)
    return None if body is None else bytes(body)


def delete_payload(message_id: int, reason: str) -> bool:
    reason = _reason(reason)
    with write_transaction() as conn:
        removed = conn.execute(delete(PAYLOADS).where(PAYLOADS.c.message_id == message_id)).rowcount
        outcome = "success" if removed else "failure"
        _audit_access(conn, "hl7.payload_delete", message_id, reason, outcome)
    return bool(removed)
