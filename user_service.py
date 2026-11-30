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

from contextlib import contextmanager

import psycopg
from sqlalchemy import bindparam, column, insert, select, table
from sqlalchemy import exc as sa_exc

from db_engine import read_only_connection, write_transaction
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
)
# Everything but the password hash, in the order of the returned dictionaries.
PUBLIC_COLUMNS = [
    USERS.c[name] for name in ("id", "username", "email", "role", "is_active", "created_at")
]


@contextmanager
def _native_errors():
    """
    Raises the native psycopg error instead of SQLAlchemy's wrapper, as before. The wrapper
    is discarded and its link to the native error cut, so the native error has no cause and
    no reference cycle, and the wrapper's copy of the message never appears in tracebacks.
    """
    try:
        yield
    except sa_exc.DBAPIError as exc:
        native = exc.orig
        if not isinstance(native, psycopg.Error):
            raise
        exc.__cause__ = None
        raise native from None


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
        with _native_errors(), write_transaction() as engine_conn:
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

    with _native_errors(), read_only_connection() as conn:
        row = conn.execute(query, {"username": username}).mappings().one_or_none()

    return dict(row) if row is not None else None


def get_user_by_id(user_id: int) -> dict | None:
    """Retrieve a user account by its ID (without the password hash)."""

    query = select(*PUBLIC_COLUMNS).where(USERS.c.id == bindparam("user_id"))

    with _native_errors(), read_only_connection() as conn:
        row = conn.execute(query, {"user_id": user_id}).mappings().one_or_none()

    return dict(row) if row is not None else None
