"""
Keeps a known older ADT^A08 from silently overwriting newer information.

Holding is off unless an operator declares, per interface, that its sender's MSH-7 carries
seconds and a UTC offset and grows with the order of its changes. The time judged is the one the
message carried when first received, and it is used only to hold an update back, never to choose
one: arrival order still applies them. Times applied are recorded whether or not ordering is on.
Interfaces are not compared with each other, so nothing is claimed about two sources' clocks, and
edits made through the API are not ordered.
"""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import column, delete, func, select, table
from sqlalchemy.dialects.postgresql import insert as upsert

from audit import log_audit_event
from db_engine import write_transaction
from identity_service import INTERFACES, ConfigurationRefused

WATERMARKS = table(
    "hl7_event_watermarks", column("interface_id"), column("patient_id"), column("message_time")
)
# A time further ahead than this is a wrong clock: trusting it would hold every later update.
MAX_CLOCK_SKEW = timedelta(minutes=10)
_TIME = re.compile(r"[0-9]{14}(\.[0-9]{1,4})?[+-][0-9]{4}")


class StaleUpdate(Exception):
    """The update would change the record and cannot be shown to be newer."""

    def __init__(self, patient_id: int | None = None):
        super().__init__(
            "This update is not newer than one already applied, or its message time cannot be "
            "used. It was held."
        )
        self.patient_id = patient_id


def comparable(value: str) -> str:
    """The value if it has the required form, otherwise empty: what is worth recording."""
    return value if _TIME.fullmatch(value) else ""


def message_time(value: str) -> datetime | None:
    if not comparable(value):
        return None
    pattern = "%Y%m%d%H%M%S.%f%z" if "." in value else "%Y%m%d%H%M%S%z"
    try:
        sent = datetime.strptime(value, pattern)
        # Converting an extreme year can overflow.
        sent = sent.astimezone(UTC)
    except ValueError, OverflowError:
        return None
    return sent if sent <= datetime.now(UTC) + MAX_CLOCK_SKEW else None


def record(conn, interface_id: int, patient_id: int, sent: datetime) -> None:
    statement = upsert(WATERMARKS).values(
        interface_id=interface_id, patient_id=patient_id, message_time=sent
    )
    conn.execute(
        statement.on_conflict_do_update(
            index_elements=["interface_id", "patient_id"],
            set_={
                "message_time": func.greatest(
                    WATERMARKS.c.message_time, statement.excluded.message_time
                )
            },
        )
    )


def check_update(
    conn, interface_id: int, patient_id: int, sent: datetime | None, changes: bool
) -> None:
    """The caller holds the patient's row lock, so the watermark cannot move underneath."""
    last = conn.execute(
        select(WATERMARKS.c.message_time).where(
            WATERMARKS.c.interface_id == interface_id, WATERMARKS.c.patient_id == patient_id
        )
    ).scalar_one_or_none()
    if changes and (sent is None or (last is not None and sent <= last)):
        raise StaleUpdate(patient_id)
    if sent is not None:
        record(conn, interface_id, patient_id, sent)


def _interface(conn, application: str, facility: str) -> int:
    found = conn.execute(
        select(INTERFACES.c.id)
        .where(
            INTERFACES.c.sending_application == application,
            INTERFACES.c.sending_facility == facility,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if found is None:
        raise ConfigurationRefused("No such interface.")
    return found


def _event(conn, action: str, interface_id: int) -> None:
    log_audit_event(
        action=action,
        resource_type="hl7_interface",
        outcome="success",
        resource_id=str(interface_id),
        details={"source": "operator"},
        connection=conn,
    )


def require_order(application: str, facility: str, required: bool) -> None:
    with write_transaction() as conn:
        interface_id = _interface(conn, application, facility)
        conn.execute(
            INTERFACES.update()
            .where(INTERFACES.c.id == interface_id)
            .values(ordered_updates=required)
        )
        action = "require" if required else "ignore"
        _event(conn, f"identity.event_order_{action}", interface_id)


def reset(application: str, facility: str) -> int:
    """Forgets the times seen from one interface, after its clock was wrong."""
    with write_transaction() as conn:
        interface_id = _interface(conn, application, facility)
        removed = conn.execute(
            delete(WATERMARKS).where(WATERMARKS.c.interface_id == interface_id)
        ).rowcount
        _event(conn, "identity.event_order_reset", interface_id)
    return removed
