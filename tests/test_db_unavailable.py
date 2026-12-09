"""
HTTP 503 for temporary database unavailability.

Only established connectivity failures (an exhausted pool, a database that cannot be reached or
that dropped the connection before any commit) become 503 with Retry-After. Everything else keeps
its previous behaviour: constraint errors, lock and statement timeouts, deadlocks and unrelated
errors stay a generic 500, and a failure raised by COMMIT itself (outcome unknown) is never
reported as a retryable 503. The exceptions below are synthetic; no database is involved.
"""

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors as pg_errors
from sqlalchemy import exc as sa_exc

import main
from db_errors import mark_commit_attempted, retryable_unavailability

SENTINEL = "SYNTH-HOST-db.internal.example:5432"


def _wrapped(native: psycopg.Error) -> sa_exc.OperationalError:
    return sa_exc.OperationalError("SELECT 1", {}, native)


def _pool_timeout() -> sa_exc.TimeoutError:
    return sa_exc.TimeoutError(f"QueuePool limit reached {SENTINEL}")


def _refused() -> psycopg.OperationalError:
    return psycopg.OperationalError(f"connection to server at {SENTINEL} failed: refused")


# --- classification -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (_pool_timeout(), "pool_exhausted"),
        (_refused(), "database_unreachable"),
        (_wrapped(_refused()), "database_unreachable"),
        (_wrapped(pg_errors.AdminShutdown("terminating")), "database_unreachable"),
        (_wrapped(pg_errors.CannotConnectNow("starting up")), "database_unreachable"),
        (_wrapped(pg_errors.TooManyConnections("too many")), "database_unreachable"),
        (_wrapped(pg_errors.ConnectionFailure("lost")), "database_unreachable"),
    ],
)
def test_connectivity_failures_are_retryable(exc, reason):
    assert retryable_unavailability(exc) == reason


@pytest.mark.parametrize(
    "exc",
    [
        _wrapped(pg_errors.QueryCanceled("statement timeout")),
        _wrapped(pg_errors.LockNotAvailable("lock timeout")),
        _wrapped(pg_errors.DeadlockDetected("deadlock")),
        _wrapped(pg_errors.SerializationFailure("serialization")),
        _wrapped(pg_errors.UniqueViolation("duplicate")),
        _wrapped(pg_errors.UndefinedTable("missing")),
        pg_errors.InsufficientPrivilege("denied"),
        sa_exc.ProgrammingError("SELECT 1", {}, pg_errors.SyntaxError("bad")),
        sa_exc.SQLAlchemyError("other"),
        RuntimeError("unrelated"),
    ],
)
def test_other_errors_are_not_classified_as_unavailable(exc):
    assert retryable_unavailability(exc) is None


def test_a_failure_raised_by_commit_is_never_retryable():
    native = _refused()
    wrapper = _wrapped(native)
    mark_commit_attempted(wrapper)

    assert retryable_unavailability(wrapper) is None
    assert retryable_unavailability(native) is None  # the form native_errors() re-raises


# --- the HTTP response --------------------------------------------------------------------


@pytest.fixture
def probes():
    saved = list(main.app.router.routes)

    def raising(make):
        def route():
            raise make()

        return route

    cases = {
        "pool": _pool_timeout,
        "refused": lambda: _wrapped(_refused()),
        "native": _refused,
        "lock": lambda: _wrapped(pg_errors.LockNotAvailable(f"lock {SENTINEL}")),
        "commit": lambda: _commit_failure(),
    }
    for name, make in cases.items():
        main.app.add_api_route(f"/__probe/{name}", raising(make), methods=["GET", "POST"])
    main.app.add_api_route(
        "/fhir/__probe/pool", raising(_pool_timeout), methods=["GET"], include_in_schema=False
    )
    try:
        yield
    finally:
        main.app.router.routes[:] = saved


def _commit_failure():
    exc = _wrapped(_refused())
    mark_commit_attempted(exc)
    return exc


@pytest.fixture
def client(probes):
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.mark.parametrize("name", ["pool", "refused", "native"])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_unavailable_database_is_503_with_retry_after_and_a_safe_body(client, name, method):
    response = client.request(method, f"/__probe/{name}")

    assert response.status_code == 503
    assert response.headers["retry-after"].isdigit()
    assert int(response.headers["retry-after"]) > 0
    assert response.json() == {"detail": "Service temporarily unavailable"}
    assert SENTINEL not in response.text


def test_fhir_routes_get_an_operation_outcome(client):
    response = client.get("/fhir/__probe/pool")

    assert response.status_code == 503
    assert response.headers["retry-after"].isdigit()
    issue = response.json()["issue"][0]
    assert response.json()["resourceType"] == "OperationOutcome"
    assert issue["code"] == "transient"
    assert SENTINEL not in response.text


def test_lock_timeout_stays_a_generic_500(client):
    response = client.get("/__probe/lock")

    assert response.status_code == 500
    assert "retry-after" not in response.headers
    assert response.text == "Internal Server Error"


def test_commit_failure_stays_a_generic_500_without_retry_after(client):
    response = client.post("/__probe/commit")

    assert response.status_code == 500
    assert "retry-after" not in response.headers
    assert response.text == "Internal Server Error"


def test_unavailability_is_logged_as_one_fixed_line(client, caplog):
    with caplog.at_level("WARNING", logger="medibridge.errors"):
        client.get("/__probe/refused")

    text = "\n".join(r.getMessage() for r in caplog.records)
    assert (
        "database unavailable reason=database_unreachable method=GET route=/__probe/refused" in text
    )
    assert SENTINEL not in text


def test_declined_errors_are_still_logged_by_the_boundary(client, caplog):
    with caplog.at_level("ERROR", logger="medibridge.errors"):
        client.get("/__probe/lock")

    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "unexpected application error category=database_error" in text
    assert "frames=" in text
    assert SENTINEL not in text
