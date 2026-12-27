"""
Restricted retention of the HL7 messages received, for synthetic data only.

A payload is kept beside its metadata record, in a table of its own, and only for an
authenticated message. No route returns it: an operator reads one with `hl7_sources.py`, which
audits the reason first. It is stored as received and is not encrypted by the application.

Both retention periods are fixed when a message is first received, from the receiving process's
settings, so no other process can shorten or lengthen them. A redelivery never stores a payload:
one that expired or was deleted stays gone.

Deleting a payload never changes how a message is processed: duplicate detection and the
message record do not depend on it. Retention is a limit, not a promise that a payload can be
replayed: one may also be absent because a storage limit was reached.
"""

import logging
import os
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import column, delete, func, insert, select, table, text, update

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from db_errors import retryable_unavailability, sqlstate
from http_policy import ConfigurationError, environment_name

PAYLOADS = table(
    "hl7_inbound_payloads",
    column("message_id"),
    column("user_id"),
    column("body"),
    column("size_bytes"),
    column("accepted_until"),
    column("rejected_until"),
    column("expires_at"),
)
# Setting: (default outside production, lowest, highest). Production keeps nothing unless told to.
SETTINGS = {
    "HL7_PAYLOAD_DAYS": (30, 0, 90),
    "HL7_REJECTED_PAYLOAD_DAYS": (7, 0, 7),
    "HL7_PAYLOAD_STORAGE_MB": (256, 1, 10240),
    "HL7_PAYLOAD_ACCOUNT_MB": (64, 1, 10240),
}
_DAYS = ("HL7_PAYLOAD_DAYS", "HL7_REJECTED_PAYLOAD_DAYS")
# A payload counts at least this much, so small messages cannot make rows without bound.
MINIMUM_COUNTED_BYTES = 4096
# Expired payloads removed as each new message arrives; `purge` removes the rest.
ARRIVAL_PURGE = 100
PURGE_BATCH = 1000
LOCK_NOT_AVAILABLE = "55P03"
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
    Stores a new message's payload on the receipt's transaction, unless retention is off or a
    storage limit is reached. A payload that cannot be stored does not refuse the message.
    """
    days = setting("HL7_PAYLOAD_DAYS")
    if not days:
        return
    rejected_days = min(days, setting("HL7_REJECTED_PAYLOAD_DAYS"))
    with _optional(conn, "payload not retained"):
        _store(conn, message_id, user_id, body, days, rejected_days)


@contextmanager
def _optional(conn, warning: str):
    """
    Payload bookkeeping inside the message's transaction: undone and logged if it fails, without
    waiting long for a locked row. A lost or unavailable database is still raised.
    """
    try:
        with conn.begin_nested():
            conn.execute(select(func.set_config("lock_timeout", "500ms", True)))
            yield
            conn.execute(text("SET LOCAL lock_timeout TO DEFAULT"))
    except Exception as exc:
        unavailable = retryable_unavailability(exc)
        if conn.invalidated or (unavailable is not None and sqlstate(exc) != LOCK_NOT_AVAILABLE):
            raise
        LOGGER.warning("%s reason=%s", warning, type(exc).__name__)


def _store(conn, message_id, user_id, body, days: int, rejected_days: int) -> None:
    size = PAYLOADS.c.size_bytes
    total, account = conn.execute(
        select(
            func.coalesce(func.sum(size), 0),
            func.coalesce(func.sum(size).filter(PAYLOADS.c.user_id == user_id), 0),
        )
    ).one()
    counted = max(len(body), MINIMUM_COUNTED_BYTES)
    megabyte = 1024 * 1024
    if (
        total + counted > setting("HL7_PAYLOAD_STORAGE_MB") * megabyte
        or account + counted > setting("HL7_PAYLOAD_ACCOUNT_MB") * megabyte
    ):
        LOGGER.warning("payload not retained reason=storage_limit")
        return
    until = func.now() + timedelta(days=days)
    conn.execute(
        insert(PAYLOADS).values(
            message_id=message_id,
            user_id=user_id,
            body=body,
            size_bytes=counted,
            accepted_until=until,
            rejected_until=func.now() + timedelta(days=rejected_days),
            expires_at=until,
        )
    )


def settle(conn, message_id: int, status: str) -> None:
    """Applies the period the message's status calls for; a rejection with none removes it."""
    payload = PAYLOADS.c
    period = payload.rejected_until if status == "rejected" else payload.accepted_until
    mine = payload.message_id == message_id
    with _optional(conn, "payload expiry not updated"):
        conn.execute(update(PAYLOADS).where(mine).values(expires_at=period))
        conn.execute(delete(PAYLOADS).where(mine, payload.expires_at <= func.now()))


def discard(conn, message_id: int) -> None:
    conn.execute(delete(PAYLOADS).where(PAYLOADS.c.message_id == message_id))


def _delete(conn, limit: int, expired_only: bool, details: dict) -> int:
    """Skips rows another transaction is removing, so cleanup never waits for one."""
    batch = select(PAYLOADS.c.message_id).limit(limit).with_for_update(skip_locked=True)
    if expired_only:
        batch = batch.where(PAYLOADS.c.expires_at <= func.now())
    removed = conn.execute(delete(PAYLOADS).where(PAYLOADS.c.message_id.in_(batch))).rowcount
    if removed:
        log_audit_event(
            action="hl7.payload_expire" if expired_only else "hl7.payload_delete",
            resource_type="hl7_message",
            outcome="success",
            details={**details, "removed": removed},
            connection=conn,
        )
    return removed


def expire_some() -> None:
    """Best effort, in a transaction of its own: cleanup must not refuse a message."""
    try:
        with write_transaction() as conn:
            _delete(conn, ARRIVAL_PURGE, True, {"source": "automatic"})
    except Exception as exc:
        LOGGER.warning("could not expire HL7 payloads: %s", type(exc).__name__)


def purge(reason: str, *, everything: bool = False) -> int:
    """An operator removes every expired payload, or with `everything` all of them."""
    details = {"source": "operator", "reason": _reason(reason)}
    total = 0
    while True:
        with write_transaction() as conn:
            removed = _delete(conn, PURGE_BATCH, not everything, details)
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
    query = select(PAYLOADS.c.body).where(
        PAYLOADS.c.message_id == message_id, PAYLOADS.c.expires_at > func.now()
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
