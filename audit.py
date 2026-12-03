import json

from sqlalchemy import column, insert, table
from sqlalchemy.engine import Connection as EngineConnection

from db_engine import write_transaction
from db_errors import native_errors

# The columns the audit insert writes; untyped, so values go to psycopg as before.
AUDIT_LOGS = table(
    "audit_logs",
    column("user_id"),
    column("action"),
    column("resource_type"),
    column("resource_id"),
    column("outcome"),
    column("details"),
)


def log_audit_event(
    action: str,
    resource_type: str,
    outcome: str,
    user_id: int | None = None,
    resource_id: str | None = None,
    details: dict | None = None,
    connection=None,
) -> None:
    """
    Record an audit event in PostgreSQL.

    When connection is provided, use the caller's
    transaction without committing it: either a SQLAlchemy
    Connection inside db_engine.write_transaction() (the
    event then commits or rolls back with the caller's write)
    or a psycopg connection. Without a connection, the event
    is written and committed in its own
    db_engine.write_transaction(); a database error is raised
    as the native psycopg error, as before.

    Never include passwords, tokens, or sensitive
    patient information in audit details.
    """

    if outcome not in ("success", "failure"):
        raise ValueError("Audit outcome must be 'success' or 'failure'.")

    def insert_event(conn):
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO audit_logs (
                    user_id,
                    action,
                    resource_type,
                    resource_id,
                    outcome,
                    details
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    action,
                    resource_type,
                    resource_id,
                    outcome,
                    json.dumps(details) if details is not None else None,
                ),
            )

    statement = insert(AUDIT_LOGS).values(
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=json.dumps(details) if details is not None else None,
    )

    if isinstance(connection, EngineConnection):
        connection.execute(statement)
    elif connection is not None:
        insert_event(connection)
    else:
        with native_errors(), write_transaction() as conn:
            conn.execute(statement)
