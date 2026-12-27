"""
Translate known PostgreSQL integrity violations into API errors.

Works with both forms a database error arrives in: psycopg's own exceptions (a
caller-supplied psycopg connection, or `native_errors()`) and SQLAlchemy's wrappers (code
on the shared engine), which carry the psycopg exception in `.orig`. The SQLSTATE and
constraint name are read from the psycopg exception in either case.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import NoReturn

import psycopg
from fastapi import HTTPException
from sqlalchemy import exc as sa_exc

ConstraintErrors = dict[str, tuple[int, str]]

# SQLSTATEs that mean the server cannot take or keep a connection right now: class 08
# (connection exception), admin_shutdown, crash_shutdown, cannot_connect_now and
# too_many_connections. A failed connect or a connection lost mid-call carries no SQLSTATE at
# all. Statement and lock timeouts (57014, 55P03), deadlocks and serialization failures are not
# listed: they are not connectivity failures and are never reported as unavailability.
UNAVAILABLE_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300"})
UNAVAILABLE_CLASS = "08"

# Set on an exception raised by COMMIT itself. Whether PostgreSQL applied the transaction is
# then unknown, so it must never be presented as a failure that is safe to retry.
_COMMIT_ATTEMPTED = "_medibridge_commit_attempted"

# SQLSTATE class 23: integrity constraint violations (unique, foreign key, check,
# exclusion, not null, restrict). Only these are ever mapped to client errors.
INTEGRITY_CLASS = "23"


def psycopg_error(exc: BaseException) -> psycopg.Error | None:
    """The psycopg exception behind `exc`: `exc` itself, or the `.orig` of a SQLAlchemy
    DBAPIError; None for anything else."""
    if isinstance(exc, psycopg.Error):
        return exc
    if isinstance(exc, sa_exc.DBAPIError) and isinstance(exc.orig, psycopg.Error):
        return exc.orig
    return None


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a native or wrapped psycopg exception, or None."""
    native = psycopg_error(exc)
    return native.sqlstate if native is not None else None


def violated_constraint(exc: BaseException) -> str | None:
    """
    The constraint named by an integrity violation (SQLSTATE class 23), native or
    wrapped; None for any other error, so a constraint name can never turn an unrelated
    failure into a client error.
    """
    native = psycopg_error(exc)
    if native is None or not (native.sqlstate or "").startswith(INTEGRITY_CLASS):
        return None
    return native.diag.constraint_name


@contextmanager
def native_errors() -> Iterator[None]:
    """
    Raises the native psycopg error instead of SQLAlchemy's wrapper, for callers whose
    contract is the native error (user data access, standalone audit events). The wrapper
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


def raise_for_constraint(
    exc: BaseException,
    known_constraints: ConstraintErrors,
) -> NoReturn:
    """
    Raise the HTTP error mapped to the violated constraint.

    The mapping is chosen per endpoint because one constraint can mean
    different things: `appointments_patient_id_fkey` fails on INSERT when the
    patient does not exist, but on DELETE when the patient still has
    appointments.

    Violations that are not in the mapping, and errors that are not integrity
    violations, are re-raised unchanged (in the form they arrived in), so an
    unexpected database problem is never reported as a client error. The HTTP error
    carries only the mapped detail, never the database message.
    """
    constraint = violated_constraint(exc)

    if constraint is not None and constraint in known_constraints:
        status_code, detail = known_constraints[constraint]
        raise HTTPException(status_code=status_code, detail=detail) from exc

    raise exc


def mark_commit_attempted(exc: BaseException) -> None:
    """Records that `exc` was raised by COMMIT, on the exception and on the driver error
    behind it, so the mark survives `native_errors()`."""
    setattr(exc, _COMMIT_ATTEMPTED, True)
    native = psycopg_error(exc)
    if native is not None:
        setattr(native, _COMMIT_ATTEMPTED, True)


# Seconds a client is asked to wait, by the reason retryable_unavailability() returns.
RETRY_AFTER_SECONDS = {"pool_exhausted": 5, "database_unreachable": 10}


def retryable_unavailability(exc: BaseException) -> str | None:
    """
    "pool_exhausted" or "database_unreachable" when `exc` is an established temporary
    connectivity failure that happened before any commit was attempted, so the request had no
    effect and may be retried; None for everything else (the caller then keeps the error as it
    was). Nothing here reads the exception's message.
    """
    if getattr(exc, _COMMIT_ATTEMPTED, False):
        return None
    if isinstance(exc, sa_exc.TimeoutError):
        return "pool_exhausted"
    native = psycopg_error(exc)
    if native is None or getattr(native, _COMMIT_ATTEMPTED, False):
        return None
    if not isinstance(native, psycopg.OperationalError):
        return None
    state = native.sqlstate
    if state is None or state.startswith(UNAVAILABLE_CLASS) or state in UNAVAILABLE_SQLSTATES:
        return "database_unreachable"
    return None
