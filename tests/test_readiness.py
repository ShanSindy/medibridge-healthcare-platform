"""
Readiness (GET /ready), separate from liveness (GET /health).

Liveness says the process is up and never touches the database. Readiness says the process can
serve requests that need the database: it runs one read-only `SELECT 1` through the shared pool
and is bounded in time. It needs no credentials, returns a fixed body that never names a host,
port, user, database or error, answers 503 when the check fails or does not finish in time,
and writes nothing.
"""

import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import db_engine
import main
import readiness
from tests.pg_helpers import verified_connection, verified_engine

READY = {"status": "ready"}
UNAVAILABLE = {"status": "unavailable"}


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture
def isolated_state(monkeypatch):
    """A fresh single-flight state, so a hung check from one test never leaks into the next."""
    monkeypatch.setattr(readiness, "_state", readiness.ReadinessCheck())


def test_ready_answers_200_with_a_fixed_body_and_needs_no_token(client, isolated_state):
    response = client.get("/ready")

    assert (response.status_code, response.json()) == (200, READY)
    assert response.headers["content-type"].startswith("application/json")


def test_ready_runs_one_read_only_statement_and_writes_nothing(
    client, isolated_state, disposable_database, monkeypatch
):
    with verified_engine(disposable_database) as engine:
        statements = []

        @event.listens_for(engine, "before_cursor_execute")
        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.strip())

        monkeypatch.setattr(db_engine, "_engine", engine)

        response = client.get("/ready")

    assert response.status_code == 200
    assert "SELECT 1" in statements
    forbidden = ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP", "TRUNCATE", "GRANT")
    assert not [s for s in statements if s.upper().startswith(forbidden)]


def test_ready_counts_no_audit_event_and_creates_no_rows(
    client, isolated_state, disposable_database
):
    with verified_connection(disposable_database) as conn:
        before = conn.execute("SELECT count(*) FROM audit_logs").fetchone()[0]

        client.get("/ready")

        assert conn.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == before


def test_liveness_stays_up_when_the_database_is_unreachable(client, isolated_state, monkeypatch):
    monkeypatch.setattr(readiness, "_probe", _failing_probe)

    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503


def _failing_probe():
    raise RuntimeError("password authentication failed for user synthetic-secret-user")


def test_a_failing_check_is_503_with_a_fixed_body_that_leaks_nothing(
    client, isolated_state, monkeypatch
):
    monkeypatch.setattr(readiness, "_probe", _failing_probe)

    response = client.get("/ready")

    assert (response.status_code, response.json()) == (503, UNAVAILABLE)
    assert "synthetic-secret-user" not in response.text
    assert "Retry-After" not in response.headers or response.headers["Retry-After"].isdigit()


def test_an_unreachable_server_is_503_within_the_connect_timeout(
    client, isolated_state, monkeypatch
):
    # A real engine pointed at a port nothing listens on, with a 1-second connect timeout.
    environment = {
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "1",
        "DB_NAME": "synthetic_unreachable",
        "DB_USER": "synthetic_user",
        "DB_PASSWORD": "synthetic-password-not-printed",
        "DB_CONNECT_TIMEOUT_SECONDS": "1",
    }
    engine = db_engine.build_engine(environment)
    monkeypatch.setattr(db_engine, "_engine", engine)
    try:
        started = time.monotonic()
        response = client.get("/ready")
        elapsed = time.monotonic() - started
    finally:
        engine.dispose()

    assert (response.status_code, response.json()) == (503, UNAVAILABLE)
    assert elapsed < readiness.TIMEOUT_SECONDS + 1
    for secret in ("127.0.0.1", "synthetic_user", "synthetic_unreachable", "not-printed"):
        assert secret not in response.text


def test_a_check_that_hangs_is_503_at_the_deadline_and_later_probes_do_not_pile_up(
    client, isolated_state, monkeypatch
):
    release = threading.Event()
    started = []

    def hanging_probe():
        started.append(1)
        release.wait(timeout=20)

    monkeypatch.setattr(readiness, "_probe", hanging_probe)
    monkeypatch.setattr(readiness, "TIMEOUT_SECONDS", 0.3)
    try:
        first_started = time.monotonic()
        first = client.get("/ready")
        first_elapsed = time.monotonic() - first_started
        second_started = time.monotonic()
        second = client.get("/ready")
        second_elapsed = time.monotonic() - second_started
    finally:
        release.set()

    assert first.status_code == second.status_code == 503
    assert 0.25 <= first_elapsed < 3
    assert second_elapsed < 0.25  # refused at once: the earlier check is still running
    assert started == [1]  # one worker, however many probes arrive while it hangs


def test_probes_that_overlap_a_healthy_check_share_its_result(isolated_state, monkeypatch):
    # Several independent health checkers (or a load test) can overlap. A healthy database must
    # not look unavailable just because another probe happens to be mid-flight.
    started = []

    def slow_but_healthy_probe():
        started.append(1)
        time.sleep(0.3)

    monkeypatch.setattr(readiness, "_probe", slow_but_healthy_probe)
    answers = []

    def probe():
        answers.append(readiness.is_ready())

    threads = [threading.Thread(target=probe) for _ in range(8)]
    for thread in threads:
        thread.start()
        time.sleep(0.01)
    for thread in threads:
        thread.join()

    assert answers == [True] * 8
    assert started == [1]  # still one probe on the database for all of them


def test_a_probe_that_joins_a_hung_check_waits_only_for_the_remaining_deadline(
    isolated_state, monkeypatch
):
    release = threading.Event()
    monkeypatch.setattr(readiness, "_probe", lambda: release.wait(timeout=20))
    monkeypatch.setattr(readiness, "TIMEOUT_SECONDS", 0.5)
    results = {}

    def first():
        results["first"] = readiness.is_ready()

    thread = threading.Thread(target=first)
    thread.start()
    time.sleep(0.3)
    joined_at = time.monotonic()
    try:
        joined = readiness.is_ready()
        waited = time.monotonic() - joined_at
        thread.join()
    finally:
        release.set()

    assert joined is False
    assert results["first"] is False
    assert waited < 0.4  # about 0.2 s remained of the first probe's deadline, not a fresh 0.5 s


def test_after_a_hung_check_finishes_readiness_recovers(client, isolated_state, monkeypatch):
    real_probe, real_timeout = readiness._probe, readiness.TIMEOUT_SECONDS
    release = threading.Event()
    monkeypatch.setattr(readiness, "_probe", lambda: release.wait(timeout=20))
    monkeypatch.setattr(readiness, "TIMEOUT_SECONDS", 0.2)
    assert client.get("/ready").status_code == 503

    release.set()
    monkeypatch.setattr(readiness, "_probe", real_probe)
    monkeypatch.setattr(readiness, "TIMEOUT_SECONDS", real_timeout)
    deadline = time.monotonic() + 10
    status = 503
    while time.monotonic() < deadline and status != 200:
        status = client.get("/ready").status_code
        time.sleep(0.05)

    assert status == 200


def test_an_exhausted_pool_is_503_within_the_deadline(
    client, isolated_state, disposable_database, monkeypatch
):
    with verified_engine(
        disposable_database, DB_POOL_SIZE="1", DB_POOL_MAX_OVERFLOW="0", DB_POOL_TIMEOUT_SECONDS="1"
    ) as engine:
        monkeypatch.setattr(db_engine, "_engine", engine)
        monkeypatch.setattr(readiness, "TIMEOUT_SECONDS", 1.5)
        with engine.connect():  # the only connection is in use
            started = time.monotonic()
            response = client.get("/ready")
            elapsed = time.monotonic() - started

    assert (response.status_code, response.json()) == (503, UNAVAILABLE)
    assert elapsed < 4


def test_ready_accepts_only_get(client, isolated_state):
    assert client.post("/ready").status_code == 405
    assert client.delete("/ready").status_code == 405
