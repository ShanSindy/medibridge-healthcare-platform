"""
Source-scoped patient identity.

A medical record number means something only within a namespace. The namespace of a message
comes from the HL7 interface an operator configured for its sending application, facility and
submitting account; message fields are checked against that configuration and never choose
a namespace by themselves.

Identifiers recorded before namespaces existed are "unscoped". Nothing assigns them a
namespace automatically. While a value exists only unscoped, a message carrying it is not
applied, until an authorized person reconciles the identifier.
"""

import re
from dataclasses import dataclass

from sqlalchemy import bindparam, column, func, insert, select, table, text, update
from sqlalchemy import exc as sa_exc

from audit import log_audit_event
from database import PATIENT_IDENTIFIERS
from db_engine import read_only_connection, write_transaction
from db_errors import sqlstate, violated_constraint
from permissions import get_allowed_roles

NAMESPACES = table(
    "identifier_namespaces",
    column("id"),
    column("code"),
    column("system"),
    column("legacy_review_note"),
    column("legacy_reviewed_through"),
    column("created_at"),
)
INTERFACES = table(
    "hl7_interfaces",
    column("id"),
    column("sending_application"),
    column("sending_facility"),
    column("user_id"),
    column("namespace_id"),
    column("assigning_authority"),
    column("allow_missing_authority"),
    column("is_active"),
    column("requires_credential"),
    column("ordered_updates"),
)
RECONCILIATIONS = table(
    "identity_reconciliations",
    column("id"),
    column("identifier_id"),
    column("patient_id"),
    column("previous_value"),
    column("new_value"),
    column("previous_system"),
    column("new_system"),
    column("actor_user_id"),
    column("reason"),
    column("created_at"),
)

# The one identifier system used before identifiers were scoped to a source. db_schema and
# migration 0005 state it too: the application does not import schema metadata.
UNSCOPED_MRN_SYSTEM = "https://medibridge.example.org/mrn"
PATIENT_IDENTIFIER_CONSTRAINT = "unique_patient_identifier"
UNIQUE_VIOLATION = "23505"
MIN_REASON_LENGTH = 10
MAX_REASON_LENGTH = 500


class SourceNotAuthorized(ValueError):
    """The account may not submit for this sender, or the sender claimed another authority."""


class ReconciliationRequired(Exception):
    """Whose record this is cannot be decided automatically. `patient_id` is the record the
    message's MRN may belong to, or None when no particular one can be named."""

    def __init__(self, patient_id: int | None = None):
        super().__init__("Patient identity requires reconciliation before this can be applied.")
        self.patient_id = patient_id


class ReconciliationRefused(Exception):
    """The requested reconciliation was not made. `status_code` is the HTTP answer."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Source:
    interface_id: int
    system: str
    # Highest unscoped identifier id an operator has cleared this namespace of, or None.
    legacy_reviewed_through: int | None
    # The operator states that this sender's MSH-7 can be compared (event_order).
    ordered_updates: bool = False


def resolve_source(
    conn,
    metadata: dict,
    authority: str | None,
    actor_id: int | None,
    interface_id: int | None = None,
) -> Source:
    """
    The configured source of a message, or SourceNotAuthorized. The interface row is locked
    for share, so it cannot be deactivated or re-pointed while the message is applied. An
    unknown sender and another account's sender are refused with the same words.
    """
    interfaces, namespaces = INTERFACES.c, NAMESPACES.c
    query = (
        select(
            interfaces.id,
            interfaces.assigning_authority,
            interfaces.allow_missing_authority,
            namespaces.system,
            namespaces.legacy_reviewed_through,
            interfaces.ordered_updates,
        )
        .select_from(INTERFACES.join(NAMESPACES, interfaces.namespace_id == namespaces.id))
        .where(
            interfaces.sending_application == bindparam("application"),
            interfaces.sending_facility == bindparam("facility"),
            interfaces.user_id == bindparam("user_id"),
            interfaces.is_active,
        )
        .with_for_update(read=True, of=[INTERFACES, NAMESPACES])
    )
    # An interface credential speaks for its own interface only; an account token only for
    # interfaces that still accept one.
    if interface_id is None:
        query = query.where(interfaces.requires_credential.is_(False))
    else:
        query = query.where(interfaces.id == interface_id)
    row = conn.execute(
        query,
        {
            "application": metadata["sending_application"],
            "facility": metadata["sending_facility"],
            "user_id": actor_id,
        },
    ).first()
    if row is None:
        raise SourceNotAuthorized("This sender is not configured for the submitting account.")

    interface_id, expected_authority, allow_missing, system, reviewed_through, ordered = row
    if authority is None:
        if not allow_missing:
            raise SourceNotAuthorized("PID-3 must name the assigning authority of the MRN.")
    elif authority != expected_authority:
        raise SourceNotAuthorized("PID-3 names an assigning authority this sender may not use.")
    return Source(interface_id, system, reviewed_through, ordered)


def require_legacy_review(conn, source: Source) -> None:
    """
    For a message whose MRN the namespace does not hold. An earlier release may have stored
    the same person under another text (another PID-3 repetition, or a message shaped
    differently then), which no rule can derive from this message. So while an unscoped
    identifier remains that the namespace has not been cleared of, nobody is created. One
    written after the clearance (by an older release during a rollback) is not covered by it.
    """
    query = select(PATIENT_IDENTIFIERS.c.id).where(
        PATIENT_IDENTIFIERS.c.system == UNSCOPED_MRN_SYSTEM
    )
    if source.legacy_reviewed_through is not None:
        query = query.where(PATIENT_IDENTIFIERS.c.id > source.legacy_reviewed_through)
    if conn.execute(query.limit(1)).first() is not None:
        raise ReconciliationRequired()


def patient_id_for_mrn(
    conn, system: str, value: str, earlier_forms: set[str] = frozenset(), *, lock: bool = True
) -> int | None:
    """
    The patient holding this MRN in the namespace, or None when nobody does.

    Raises ReconciliationRequired while any unscoped identifier could be this one: the value
    itself, or one of the earlier_forms an older release may have stored it as. That holds even
    when the namespace also holds the value, because two records may then describe one person.

    One statement, so both are read from one snapshot. With lock, the rows are locked for
    share, so a concurrent reconciliation cannot move one while the message is applied.
    """
    identifiers = PATIENT_IDENTIFIERS.c
    query = select(identifiers.system, identifiers.value, identifiers.patient_id).where(
        identifiers.system.in_([system, UNSCOPED_MRN_SYSTEM]),
        identifiers.value.in_(sorted({value, *earlier_forms})),
    )
    if lock:
        query = query.with_for_update(read=True)
    found = {(row.system, row.value): row.patient_id for row in conn.execute(query)}
    unscoped = sorted(key for key in found if key[0] == UNSCOPED_MRN_SYSTEM)
    if unscoped:
        exact = (UNSCOPED_MRN_SYSTEM, value)
        raise ReconciliationRequired(found[exact if exact in found else unscoped[0]])
    return found.get((system, value))


# --- operator configuration ----------------------------------------------------------------

USERS = table("users", column("id"), column("username"), column("role"), column("is_active"))


class ConfigurationRefused(Exception):
    """The requested interface configuration was not made."""


def _configuration_event(conn, action: str, resource_type: str, resource_id: int) -> None:
    log_audit_event(
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        outcome="success",
        details={"source": "operator"},
        connection=conn,
    )


def add_namespace(code: str, system: str, legacy_review_note: str | None = None) -> int:
    if legacy_review_note is not None:
        legacy_review_note = _review_note(legacy_review_note)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", code):
        raise ConfigurationRefused("The code must be lower-case letters, digits, - or _.")
    if not re.fullmatch(r"[a-z][a-z0-9+.-]*:\S+", system) or len(system) > 255:
        raise ConfigurationRefused("The system must be an absolute URI of at most 255 characters.")
    if system.rstrip("/").casefold() == UNSCOPED_MRN_SYSTEM.casefold():
        raise ConfigurationRefused("That system is the unscoped one and cannot be a namespace.")
    try:
        with write_transaction() as conn:
            used = conn.execute(
                select(PATIENT_IDENTIFIERS.c.id)
                .where(PATIENT_IDENTIFIERS.c.system == system)
                .limit(1)
            ).first()
            if used is not None:
                raise ConfigurationRefused(
                    "Identifiers already use that system; a namespace cannot take them over."
                )
            namespace_id = conn.execute(
                insert(NAMESPACES).values(code=code, system=system).returning(NAMESPACES.c.id)
            ).scalar_one()
            if legacy_review_note is not None:
                _set_legacy_review(conn, namespace_id, legacy_review_note)
            _configuration_event(
                conn, "identity.namespace_create", "identifier_namespace", namespace_id
            )
    except sa_exc.IntegrityError as exc:
        if sqlstate(exc) != UNIQUE_VIOLATION:
            raise
        raise ConfigurationRefused("That code or system is already declared.") from None
    return namespace_id


_CREDENTIALED = text(
    "SELECT 1 FROM hl7_interface_credentials c JOIN hl7_interfaces i ON i.id = c.interface_id "
    "WHERE i.user_id = :user_id LIMIT 1"
)


def add_interface(
    *,
    application: str,
    facility: str,
    username: str,
    namespace: str,
    assigning_authority: str | None = None,
    allow_missing_authority: bool = False,
) -> int:
    """Binds a sender to the account that submits for it and to the namespace of its MRNs."""
    for value in (application, facility, assigning_authority):
        if value is not None and (not value or value != value.strip() or len(value) > 227):
            raise ConfigurationRefused("Sender values must be 1 to 227 characters, untrimmed.")
    if assigning_authority is None and not allow_missing_authority:
        raise ConfigurationRefused("Name an assigning authority or allow a missing one.")
    try:
        with write_transaction() as conn:
            account = conn.execute(
                select(USERS.c.id, USERS.c.role, USERS.c.is_active).where(
                    USERS.c.username == username
                )
            ).first()
            if account is None or not account.is_active:
                raise ConfigurationRefused("No active account has that username.")
            if account.role not in get_allowed_roles("patients:write"):
                raise ConfigurationRefused("That account's role cannot submit HL7 messages.")
            namespace_id = conn.execute(
                select(NAMESPACES.c.id).where(NAMESPACES.c.code == namespace)
            ).scalar_one_or_none()
            if namespace_id is None:
                raise ConfigurationRefused("Unknown namespace.")
            # Serializes with issuing a credential for another interface of this account.
            conn.execute(select(USERS.c.id).where(USERS.c.id == account.id).with_for_update())
            if conn.execute(_CREDENTIALED, {"user_id": account.id}).first() is not None:
                raise ConfigurationRefused(
                    "That account owns an interface with a credential and takes no other."
                )
            interface_id = conn.execute(
                insert(INTERFACES)
                .values(
                    sending_application=application,
                    sending_facility=facility,
                    user_id=account.id,
                    namespace_id=namespace_id,
                    assigning_authority=assigning_authority,
                    allow_missing_authority=allow_missing_authority,
                )
                .returning(INTERFACES.c.id)
            ).scalar_one()
            _configuration_event(conn, "identity.interface_create", "hl7_interface", interface_id)
    except sa_exc.IntegrityError as exc:
        if sqlstate(exc) != UNIQUE_VIOLATION:
            raise
        raise ConfigurationRefused("That sending application and facility exist already.") from None
    return interface_id


def _review_note(note: str) -> str:
    note = note.strip()
    if not MIN_REASON_LENGTH <= len(note) <= MAX_REASON_LENGTH or not note.isprintable():
        raise ConfigurationRefused(
            f"A reason of {MIN_REASON_LENGTH} to {MAX_REASON_LENGTH} printable characters "
            "is required."
        )
    return note


def _set_legacy_review(conn, namespace_id: int, note: str | None) -> None:
    through = None
    if note is not None:
        through = conn.execute(
            select(func.coalesce(func.max(PATIENT_IDENTIFIERS.c.id), 0)).where(
                PATIENT_IDENTIFIERS.c.system == UNSCOPED_MRN_SYSTEM
            )
        ).scalar_one()
    conn.execute(
        update(NAMESPACES)
        .where(NAMESPACES.c.id == namespace_id)
        .values(legacy_review_note=note, legacy_reviewed_through=through)
    )
    action = "identity.legacy_review_withdraw" if note is None else "identity.legacy_review"
    _configuration_event(conn, action, "identifier_namespace", namespace_id)


def _change_legacy_review(namespace: str, note: str | None) -> None:
    with write_transaction() as conn:
        namespace_id = conn.execute(
            select(NAMESPACES.c.id).where(NAMESPACES.c.code == namespace).with_for_update()
        ).scalar_one_or_none()
        if namespace_id is None:
            raise ConfigurationRefused("Unknown namespace.")
        _set_legacy_review(conn, namespace_id, note)


def confirm_legacy_review(namespace: str, note: str) -> None:
    """
    Records that no unscoped identifier now held belongs to a patient of this namespace's
    register, whichever sender issued it. Every interface of the namespace may then register.
    """
    _change_legacy_review(namespace, _review_note(note))


def withdraw_legacy_review(namespace: str) -> None:
    _change_legacy_review(namespace, None)


def set_interface_active(application: str, facility: str, active: bool) -> None:
    with write_transaction() as conn:
        interface_id = conn.execute(
            update(INTERFACES)
            .where(
                INTERFACES.c.sending_application == application,
                INTERFACES.c.sending_facility == facility,
            )
            .values(is_active=active)
            .returning(INTERFACES.c.id)
        ).scalar_one_or_none()
        if interface_id is None:
            raise ConfigurationRefused("No such interface.")
        action = "identity.interface_activate" if active else "identity.interface_deactivate"
        _configuration_event(conn, action, "hl7_interface", interface_id)


def list_interfaces() -> list[dict]:
    interfaces, namespaces = INTERFACES.c, NAMESPACES.c
    query = (
        select(
            interfaces.sending_application,
            interfaces.sending_facility,
            USERS.c.username,
            namespaces.code.label("namespace"),
            interfaces.assigning_authority,
            interfaces.allow_missing_authority,
            interfaces.is_active,
            interfaces.requires_credential,
            interfaces.ordered_updates,
        )
        .select_from(
            INTERFACES.join(NAMESPACES, interfaces.namespace_id == namespaces.id).join(
                USERS, interfaces.user_id == USERS.c.id
            )
        )
        .order_by(interfaces.sending_application, interfaces.sending_facility)
    )
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


# --- reconciliation ------------------------------------------------------------------------


def list_unscoped_identifiers(limit: int, offset: int, value: str | None = None) -> list[dict]:
    identifiers = PATIENT_IDENTIFIERS.c
    query = (
        select(
            identifiers.id.label("identifier_id"),
            identifiers.patient_id,
            identifiers.value,
            identifiers.system,
        )
        .where(identifiers.system == UNSCOPED_MRN_SYSTEM)
        .order_by(identifiers.id)
        .limit(limit)
        .offset(offset)
    )
    if value is not None:
        query = query.where(identifiers.value == value)
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def list_namespaces() -> list[dict]:
    namespaces = NAMESPACES.c
    query = select(
        namespaces.code,
        namespaces.system,
        namespaces.legacy_review_note,
        namespaces.legacy_reviewed_through,
    ).order_by(namespaces.code)
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def list_reconciliations(limit: int, offset: int) -> list[dict]:
    history = RECONCILIATIONS.c
    query = (
        select(*(history[c.name] for c in RECONCILIATIONS.columns))
        .order_by(history.id.desc())
        .limit(limit)
        .offset(offset)
    )
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def reconcile_identifier(
    identifier_id: int,
    *,
    namespace: str,
    expected_system: str,
    expected_value: str,
    value: str,
    reason: str,
    actor_id: int,
) -> dict:
    """
    Moves one identifier into a namespace and records who did it and why. `value` is the MRN
    as that source issues it, which the caller asserts: it may differ from the stored text,
    which an earlier release could have taken from another PID-3 repetition or left undecoded.
    The identifier stays with its patient: no patient is merged or changed. `expected_system`
    and `expected_value` are what the caller last saw, so a change made from a stale view is
    refused. The same call corrects an
    earlier wrong assignment or value. If the namespace already holds the value, nothing
    changes: two records may describe one person, which needs investigation.
    """
    value = value.strip()
    if not value or len(value) > 100 or not value.isprintable():
        raise ReconciliationRefused("A value of 1 to 100 printable characters is required.", 422)
    reason = reason.strip()
    if not (namespace.isprintable() and expected_system.isprintable() and reason.isprintable()):
        raise ReconciliationRefused("Control characters are not accepted.", 422)
    if not MIN_REASON_LENGTH <= len(reason) <= MAX_REASON_LENGTH:
        raise ReconciliationRefused(
            f"A reason of {MIN_REASON_LENGTH} to {MAX_REASON_LENGTH} characters is required.", 422
        )
    identifiers = PATIENT_IDENTIFIERS.c
    try:
        with write_transaction() as conn:
            new_system = conn.execute(
                select(NAMESPACES.c.system).where(NAMESPACES.c.code == namespace)
            ).scalar_one_or_none()
            if new_system is None:
                raise ReconciliationRefused("Unknown namespace.", 422)

            current = conn.execute(
                select(identifiers.patient_id, identifiers.system, identifiers.value)
                .where(identifiers.id == identifier_id)
                .with_for_update()
            ).first()
            if current is None:
                raise ReconciliationRefused("Identifier not found.", 404)
            patient_id, system, previous_value = current
            if (system, previous_value) != (expected_system, expected_value):
                raise ReconciliationRefused("The identifier was changed by someone else.", 409)
            if system == new_system and previous_value == value:
                raise ReconciliationRefused("The identifier is already recorded that way.", 409)

            conn.execute(
                update(PATIENT_IDENTIFIERS)
                .where(identifiers.id == identifier_id)
                .values(system=new_system, value=value)
            )
            record = {
                "identifier_id": identifier_id,
                "patient_id": patient_id,
                "previous_value": previous_value,
                "new_value": value,
                "previous_system": system,
                "new_system": new_system,
                "actor_user_id": actor_id,
                "reason": reason,
            }
            conn.execute(insert(RECONCILIATIONS).values(record))
            log_audit_event(
                action="identity.reconcile",
                resource_type="patient",
                resource_id=str(patient_id),
                outcome="success",
                user_id=actor_id,
                details={"identifier_id": identifier_id},
                connection=conn,
            )
    except sa_exc.IntegrityError as exc:
        if (
            sqlstate(exc) != UNIQUE_VIOLATION
            or violated_constraint(exc) != PATIENT_IDENTIFIER_CONSTRAINT
        ):
            raise
        raise ReconciliationRefused(
            "The namespace already holds this value for another record. Investigate both "
            "records; nothing was changed.",
            409,
        ) from None
    return record
