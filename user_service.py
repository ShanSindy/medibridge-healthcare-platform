"""
User accounts.

Lookups (get_user_by_username, get_user_by_id) use the shared SQLAlchemy engine through
db_engine.read_only_connection(); create_user without `conn` uses
db_engine.write_transaction(). Both run with the engine's statement and lock timeouts.
Errors keep their previous form: a database error is raised as the native psycopg error
alone, without SQLAlchemy's wrapper in its chain, so callers that inspect
UniqueViolation, CheckViolation or their diagnostics see exactly what they saw before.
As before, PostgreSQL's own DETAIL for a CHECK or NOT NULL violation of users contains
the failing row, password hash included: such errors must not be logged or shown
verbatim (the provisioning CLI reports only the SQLSTATE).

create_user(conn=...) is the provisioning CLI's path (provision_user.py): it runs a plain
psycopg INSERT on the caller's own connection and transaction, which the caller has
already verified and will commit or roll back. That path never touches the shared engine.

Password hashing happens before any connection or transaction is opened.
"""

from sqlalchemy import bindparam, column, insert, select, table

from audit import log_audit_event
from db_engine import read_only_connection, write_transaction
from db_errors import native_errors
from security import hash_password

# Untyped, so values come back exactly as psycopg returns them, as before.
USERS = table(
    "users",
    column("id"),
    column("username"),
    column("email"),
    column("password_hash"),
    column("role"),
    column("is_active"),
    column("created_at"),
    column("credentials_version"),
)
# Everything but the password hash and the credential version, in the order of the returned
# dictionaries.
PUBLIC_COLUMNS = [
    USERS.c[name] for name in ("id", "username", "email", "role", "is_active", "created_at")
]
# Token validation needs the version; get_current_user never returns it.
ACCOUNT_COLUMNS = [*PUBLIC_COLUMNS, USERS.c.credentials_version]


def create_user(
    username: str,
    email: str,
    password: str,
    role: str = "viewer",
    *,
    conn=None,
) -> dict:
    """
    Create a user account with a securely hashed password.

    Without `conn`, the user is inserted in its own write transaction on the shared engine
    and committed. With a caller-owned psycopg `conn`, the INSERT runs in that connection's
    current transaction and is neither committed nor rolled back here: the caller owns the
    transaction and decides its outcome.
    """

    password_hash = hash_password(password)

    query = """
        INSERT INTO users (
            username,
            email,
            password_hash,
            role
        )
        VALUES (%s, %s, %s, %s)
        RETURNING id, username, email, role, is_active, created_at;
    """
    params = (username, email, password_hash, role)

    if conn is None:
        statement = (
            insert(USERS)
            .values(username=username, email=email, password_hash=password_hash, role=role)
            .returning(*PUBLIC_COLUMNS)
        )
        with native_errors(), write_transaction() as engine_conn:
            created = engine_conn.execute(statement).mappings().one()
        return dict(created)

    with conn.cursor() as cur:
        cur.execute(query, params)
        row = cur.fetchone()

    return {
        "id": row[0],
        "username": row[1],
        "email": row[2],
        "role": row[3],
        "is_active": row[4],
        "created_at": row[5],
    }


def get_user_by_username(username: str) -> dict | None:
    """Retrieve a user account by username (exact match) for authentication."""

    query = select(*USERS.c).where(USERS.c.username == bindparam("username"))

    with native_errors(), read_only_connection() as conn:
        row = conn.execute(query, {"username": username}).mappings().one_or_none()

    return dict(row) if row is not None else None


def get_user_by_id(user_id: int) -> dict | None:
    """
    Retrieve a user account by its ID, without the password hash. The dictionary includes
    `credentials_version` for token validation: callers must not return it to clients.
    """

    query = select(*ACCOUNT_COLUMNS).where(USERS.c.id == bindparam("user_id"))

    with native_errors(), read_only_connection() as conn:
        row = conn.execute(query, {"user_id": user_id}).mappings().one_or_none()

    return dict(row) if row is not None else None


# --- account lifecycle (operator CLI) ----------------------------------------------------
#
# Each function takes the caller's psycopg connection and neither commits nor rolls back: the
# caller owns the transaction. The row is locked (SELECT ... FOR UPDATE) before it is
# changed, so concurrent lifecycle changes serialize. Every change that alters what a token
# may do increments credentials_version in the same statement, and writes its audit event in
# that same transaction, so the change, the version and the audit commit or roll back together.
# A call that changes nothing (already in the requested state) increments nothing and writes
# no audit event.
#
# The password hash is computed by the caller before the transaction opens (see
# hash_password_for_rotation), so Argon2 work never holds a database lock.

LIFECYCLE_SOURCE = {"source": "operator_cli"}


def hash_password_for_rotation(password: str) -> str:
    return hash_password(password)


def _locked_account(conn, username: str):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, username, is_active, credentials_version FROM users "
            "WHERE username = %s FOR UPDATE",
            (username,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "username": row[1],
        "is_active": row[2],
        "credentials_version": row[3],
    }


def _audit_lifecycle(conn, action: str, account: dict) -> None:
    log_audit_event(
        action=action,
        resource_type="user",
        outcome="success",
        user_id=None,
        resource_id=str(account["id"]),
        details=dict(LIFECYCLE_SOURCE),
        connection=conn,
    )


def rotate_password(conn, username: str, password_hash: str) -> dict | None:
    """
    Replace a user's password hash and increment credentials_version, so every token issued
    before the rotation stops working. Returns None when no such user exists.
    """

    account = _locked_account(conn, username)
    if account is None:
        return None

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET password_hash = %s, "
            "credentials_version = credentials_version + 1 "
            "WHERE id = %s RETURNING credentials_version",
            (password_hash, account["id"]),
        )
        account["credentials_version"] = cur.fetchone()[0]

    _audit_lifecycle(conn, "user.password_rotated", account)
    return {**account, "changed": True}


def set_account_active(conn, username: str, active: bool) -> dict | None:
    """
    Deactivate or reactivate an account. A change increments credentials_version (which
    invalidates every token issued before it) and writes its audit event. Requesting the
    state the account already has changes nothing. Returns None when no such user exists.
    """

    account = _locked_account(conn, username)
    if account is None:
        return None

    if account["is_active"] == active:
        return {**account, "changed": False}

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET is_active = %s, credentials_version = credentials_version + 1 "
            "WHERE id = %s RETURNING is_active, credentials_version",
            (active, account["id"]),
        )
        account["is_active"], account["credentials_version"] = cur.fetchone()

    _audit_lifecycle(conn, "user.reactivated" if active else "user.deactivated", account)
    return {**account, "changed": True}
