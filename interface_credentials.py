"""
Credentials for HL7 interfaces: one secret per credential, bound to one interface, expiring and
revocable. A credential is accepted only by POST /hl7/interface/adt, so its holder can submit
that interface's messages and nothing else. Only a SHA-256 of the secret is stored; the secret
is 32 random bytes, so it needs no password hashing. Issued and revoked by an operator
(hl7_sources.py).
"""

import hashlib
import hmac
import re
import secrets

from sqlalchemy import column, func, insert, select, table, update

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from identity_service import INTERFACES, USERS, ConfigurationRefused, SourceNotAuthorized
from permissions import get_allowed_roles

SCHEME = "Interface"
DEFAULT_DAYS = 90
MAX_DAYS = 365
# Enough to rotate without an outage: the old one and the new one.
MAX_USABLE_PER_INTERFACE = 2
_KEY_ID = re.compile(r"[0-9a-f]{16}")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43}")

CREDENTIALS = table(
    "hl7_interface_credentials",
    column("id"),
    column("interface_id"),
    column("key_id"),
    column("secret_sha256"),
    column("created_at"),
    column("expires_at"),
    column("revoked_at"),
)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def _usable():
    return (CREDENTIALS.c.revoked_at.is_(None), CREDENTIALS.c.expires_at > func.clock_timestamp())


def _owner_may_send():
    return (USERS.c.is_active, USERS.c.role.in_(get_allowed_roles("patients:write")))


def authenticate(authorization: str | None) -> dict | None:
    """
    The interface an `Authorization: Interface <key id>.<secret>` header proves, or None. Every
    failure looks the same to the caller: unknown, wrong, expired, revoked, or a deactivated
    interface or owning account.
    """
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.casefold() != SCHEME.casefold():
        return None
    key_id, _, secret = value.strip().partition(".")
    if not (_KEY_ID.fullmatch(key_id) and _SECRET.fullmatch(secret)):
        return None
    credentials, interfaces = CREDENTIALS.c, INTERFACES.c
    query = (
        select(
            credentials.secret_sha256,
            credentials.id.label("credential_id"),
            interfaces.id,
            interfaces.user_id,
        )
        .select_from(
            CREDENTIALS.join(INTERFACES, credentials.interface_id == interfaces.id).join(
                USERS, interfaces.user_id == USERS.c.id
            )
        )
        .where(credentials.key_id == key_id, *_usable(), interfaces.is_active, *_owner_may_send())
    )
    with read_only_connection() as conn:
        found = conn.execute(query).first()
    expected = found.secret_sha256 if found else "0" * 64
    if not hmac.compare_digest(_digest(secret), expected) or found is None:
        return None
    return {
        "interface_id": found.id,
        "user_id": found.user_id,
        "credential_id": found.credential_id,
    }


def confirm(conn, principal: dict) -> None:
    """
    Checks the credential again on the message's own transaction, and holds its row and the
    account's until that commits. Authentication happened before the body was read, so it may
    have been revoked, expired or its account deactivated since: then SourceNotAuthorized.
    """
    for statement in (
        select(CREDENTIALS.c.id).where(CREDENTIALS.c.id == principal["credential_id"], *_usable()),
        select(USERS.c.id).where(USERS.c.id == principal["user_id"], *_owner_may_send()),
    ):
        if conn.execute(statement.with_for_update(read=True)).first() is None:
            raise SourceNotAuthorized("This sender is not configured for the submitting account.")


def _interface(conn, application: str, facility: str):
    interfaces = INTERFACES.c
    found = conn.execute(
        select(interfaces.id, interfaces.user_id)
        .where(
            interfaces.sending_application == application,
            interfaces.sending_facility == facility,
        )
        .with_for_update()
    ).first()
    if found is None:
        raise ConfigurationRefused("No such interface.")
    return found


def _event(conn, action: str, resource_type: str, resource_id: int) -> None:
    log_audit_event(
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        outcome="success",
        details={"source": "operator"},
        connection=conn,
    )


def issue(application: str, facility: str, days: int = DEFAULT_DAYS) -> str:
    """
    A new credential for the interface, as the value of the Authorization header after the
    scheme. It is returned once and cannot be recovered. The owning account must have no other
    interface, so that one interface's holder can never touch another's records.
    """
    if not 1 <= days <= MAX_DAYS:
        raise ConfigurationRefused(f"A credential lasts 1 to {MAX_DAYS} days.")
    key_id, secret = secrets.token_hex(8), secrets.token_urlsafe(32)
    with write_transaction() as conn:
        interface = _interface(conn, application, facility)
        # The account row serializes this with add_interface for the same account.
        conn.execute(select(USERS.c.id).where(USERS.c.id == interface.user_id).with_for_update())
        owned = conn.execute(
            select(func.count())
            .select_from(INTERFACES)
            .where(INTERFACES.c.user_id == interface.user_id)
        ).scalar_one()
        if owned != 1:
            raise ConfigurationRefused(
                "The owning account has other interfaces; give this one its own account."
            )
        usable = conn.execute(
            select(func.count())
            .select_from(CREDENTIALS)
            .where(CREDENTIALS.c.interface_id == interface.id, *_usable())
        ).scalar_one()
        if usable >= MAX_USABLE_PER_INTERFACE:
            raise ConfigurationRefused("Revoke a credential first: two are already usable.")
        credential_id = conn.execute(
            insert(CREDENTIALS)
            .values(
                interface_id=interface.id,
                key_id=key_id,
                secret_sha256=_digest(secret),
                expires_at=func.now() + func.make_interval(0, 0, 0, days),
            )
            .returning(CREDENTIALS.c.id)
        ).scalar_one()
        _event(conn, "identity.credential_issue", "hl7_interface_credential", credential_id)
    return f"{key_id}.{secret}"


def revoke(key_id: str) -> None:
    with write_transaction() as conn:
        credential_id = conn.execute(
            update(CREDENTIALS)
            .where(CREDENTIALS.c.key_id == key_id, CREDENTIALS.c.revoked_at.is_(None))
            .values(revoked_at=func.now())
            .returning(CREDENTIALS.c.id)
        ).scalar_one_or_none()
        if credential_id is None:
            raise ConfigurationRefused("No unrevoked credential has that key id.")
        _event(conn, "identity.credential_revoke", "hl7_interface_credential", credential_id)


def require_credential(application: str, facility: str, required: bool) -> None:
    """Whether the interface's messages are refused from account tokens."""
    with write_transaction() as conn:
        interface = _interface(conn, application, facility)
        usable = select(CREDENTIALS.c.id).where(
            CREDENTIALS.c.interface_id == interface.id, *_usable()
        )
        if required and conn.execute(usable.limit(1)).first() is None:
            raise ConfigurationRefused("Issue a credential first: the sender would be locked out.")
        conn.execute(
            update(INTERFACES)
            .where(INTERFACES.c.id == interface.id)
            .values(requires_credential=required)
        )
        action = "require" if required else "allow_account"
        _event(conn, f"identity.credential_{action}", "hl7_interface", interface.id)


def list_credentials() -> list[dict]:
    """Never the secret or its digest."""
    credentials, interfaces = CREDENTIALS.c, INTERFACES.c
    query = (
        select(
            interfaces.sending_application,
            interfaces.sending_facility,
            credentials.id,
            credentials.key_id,
            credentials.expires_at,
            credentials.revoked_at,
        )
        .select_from(CREDENTIALS.join(INTERFACES, credentials.interface_id == interfaces.id))
        .order_by(credentials.id)
    )
    with read_only_connection() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]
