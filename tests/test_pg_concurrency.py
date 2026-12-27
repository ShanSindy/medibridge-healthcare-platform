"""
Deterministic concurrency tests against real PostgreSQL.

Each scenario uses three connections to this session's disposable database:

- A: a direct, identity-checked connection that holds an uncommitted write;
- B: the application's own connection, used by the real service code in a worker
  thread: a pooled engine connection inside `write_transaction()` (`appointment_service`
  and `hl7_service`);
- an autocommit observer that waits until PostgreSQL reports that B is blocked
  by A (`pg_blocking_pids`), before A is committed or rolled back.

Observation only: the service module's `write_transaction` is wrapped so that the test
can verify the connection's database identity and record its backend PID and lock
settings. The wrapper hands over the real connection; SQL, transactions and constraints
are untouched. B uses its own small engine (lock and statement timeouts of 20 s and
40 s, stricter than the PGOPTIONS session values, so those are the transaction-local
values B runs with), and B disposes it when done so its backend is seen to close.

Bounds. Every connection opened during these tests, including B's, gets
`lock_timeout` and `statement_timeout` from PGOPTIONS (set only for the test).
The observer waits at most OBSERVE_SECONDS for the blocking relationship, which
leaves LOCK_TIMEOUT_MS - OBSERVE_SECONDS of margin to release A before B would
give up on its own. The worker is joined for at most JOIN_SECONDS, which is
longer than B's statement timeout. If the worker cannot be shown to have
finished, the test run stops rather than continue into database cleanup.
"""

import os
import queue
import sys
import threading
import time
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import exc as sa_exc

import appointment_service
import db_engine
import hl7_service
from hl7_parser import message_digest
from models import AppointmentCreate
from tests import db_safety
from tests.conftest import STAND_IN_SYSTEM
from tests.pg_helpers import verified_engine

CONNECT_TIMEOUT_SECONDS = 10
LOCK_TIMEOUT_MS = 30_000
STATEMENT_TIMEOUT_MS = 45_000
OBSERVE_SECONDS = 15
JOIN_SECONDS = 60
CONTAINMENT_SECONDS = 15
POLL_SECONDS = 0.05


# --- infrastructure --------------------------------------------------------------------


@pytest.fixture
def bounded_connections(monkeypatch):
    """Applies connect, lock and statement timeouts to every libpq connection in the test."""
    monkeypatch.setenv("PGCONNECT_TIMEOUT", str(CONNECT_TIMEOUT_SECONDS))
    monkeypatch.setenv(
        "PGOPTIONS",
        f"-c lock_timeout={LOCK_TIMEOUT_MS} -c statement_timeout={STATEMENT_TIMEOUT_MS}",
    )


@pytest.fixture
def connect(disposable_database, bounded_connections):
    """Identity-checked connections to this session's disposable database, all closed after."""
    opened = []

    def open_connection(autocommit):
        conn = psycopg.connect(
            **disposable_database.config.connect_kwargs(disposable_database.name),
            autocommit=autocommit,
        )
        opened.append(conn)
        verify_identity(conn, disposable_database)
        if not autocommit:
            conn.commit()  # end the identity check's transaction; A starts clean
        return conn

    yield open_connection
    for conn in opened:
        if not conn.closed:
            if not conn.autocommit:
                conn.rollback()
            conn.close()


def verify_identity(conn, disposable_database):
    assert conn.info.dbname == disposable_database.name
    found, role_oid = db_safety.fetch_identity(conn, disposable_database.name)
    db_safety.check_identity(
        session_name=disposable_database.name,
        created=disposable_database.created,
        found=found,
        current_role_oid=role_oid,
        require_marker=True,
    )


def observe_worker_transaction(monkeypatch, disposable_database, module=appointment_service):
    """
    Wraps `module.write_transaction`; returns a dict filled in when the worker is inside
    its transaction. Reads run on that transaction (they do not end it).
    """
    real_write_transaction = module.write_transaction
    seen = {"connected": threading.Event(), "stopped": threading.Event()}

    @contextmanager
    def observed_write_transaction():
        if seen["stopped"].is_set():
            raise RuntimeError("worker containment is active; no new connections")
        with real_write_transaction() as conn:
            verify_identity(conn.connection.driver_connection, disposable_database)
            seen["pid"], seen["backend_start"], seen["role"] = conn.exec_driver_sql(
                "SELECT pid, backend_start, usename FROM pg_stat_activity "
                "WHERE pid = pg_backend_pid()"
            ).one()
            for name in ("lock_timeout", "statement_timeout", "transaction_isolation"):
                key = "isolation" if name == "transaction_isolation" else name
                seen[key] = conn.exec_driver_sql(f"SHOW {name}").scalar_one()
            seen["connected"].set()
            yield conn

    monkeypatch.setattr(module, "write_transaction", observed_write_transaction)
    return seen


@pytest.fixture
def worker_engine(disposable_database, bounded_connections, monkeypatch):
    """B's engine: one connection, 20 s lock and 40 s statement timeouts."""
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_LOCK_TIMEOUT_SECONDS="20",
        DB_STATEMENT_TIMEOUT_SECONDS="40",
    ) as engine:
        monkeypatch.setattr(db_engine, "_engine", engine)
        yield engine


def run_race(connect, seen, hold, operation, finish, disposable_database):
    """
    A runs `hold(cursor)` without committing. B runs `operation()` in a worker thread.
    Waits until PostgreSQL reports A blocking B, then commits or rolls back A and
    collects B's outcome. Returns (outcome, evidence); outcome is ("ok", value) or
    ("error", exception).
    """
    a = connect(autocommit=False)
    observer = connect(autocommit=True)
    a_pid = a.info.backend_pid
    results = queue.Queue()

    def worker():
        try:
            results.put(("ok", operation()))
        except BaseException as exc:  # every outcome, including failures, goes to the test
            results.put(("error", exc))

    thread = threading.Thread(target=worker, name="pg-race-worker")
    evidence = {"a_pid": a_pid}
    try:
        with a.cursor() as cursor:
            hold(cursor)
        thread.start()

        deadline = time.monotonic() + OBSERVE_SECONDS
        assert seen["connected"].wait(timeout=OBSERVE_SECONDS), "worker never connected"
        b_pid = seen["pid"]
        evidence.update(
            b_pid=b_pid,
            b_lock_timeout=seen["lock_timeout"],
            b_statement_timeout=seen["statement_timeout"],
            b_isolation=seen["isolation"],
        )
        assert b_pid != a_pid
        while True:
            row = observer.execute(
                "SELECT pg_blocking_pids(pid), wait_event_type, datname, query "
                "FROM pg_stat_activity WHERE pid = %s",
                (b_pid,),
            ).fetchone()
            if row is not None and a_pid in row[0] and row[1] == "Lock":
                evidence.update(blocked_by=row[0], database=row[2], b_query=row[3])
                break
            if not thread.is_alive():
                pytest.fail(f"worker finished before it was blocked by A: {results.queue}")
            if time.monotonic() > deadline:
                pytest.fail(f"B was not observed blocked by A within {OBSERVE_SECONDS}s: {row}")
            time.sleep(POLL_SECONDS)  # polling interval only; never a correctness condition

        a.commit() if finish == "commit" else a.rollback()
    finally:
        # Each step runs even if an earlier one raises, so A is always closed, the
        # worker is always contained and the observer is always closed.
        try:
            if not a.closed:
                try:
                    a.rollback()
                finally:
                    a.close()
        finally:
            try:
                contain_worker(thread, seen, disposable_database)
            finally:
                observer.close()

    outcome = results.get_nowait()
    evidence["b_closed"] = wait_until_backend_gone(connect, evidence.get("b_pid"))
    evidence["database_matches"] = evidence.get("database") == disposable_database.name
    return outcome, evidence


def contain_worker(thread, seen, disposable_database):
    """
    Joins the worker. If it outlives JOIN_SECONDS, blocks new worker connections,
    terminates B's own backend (identity verified) and joins again. If the thread
    still runs, or B's backend cannot be identified and terminated, the process exits
    at once: no fixture teardown may run while a live worker could still write.
    """
    if thread.ident is None:
        return
    thread.join(JOIN_SECONDS)
    if not thread.is_alive():
        return
    seen["stopped"].set()
    try:
        terminate_worker_backend(seen, disposable_database)
        thread.join(CONTAINMENT_SECONDS)
        problem = "the worker thread still runs after its backend was terminated"
    except Exception as exc:  # any failure to contain B ends the run below
        problem = f"B's backend could not be terminated safely: {exc}"
    if thread.is_alive():
        sys.stderr.write(f"\nSTOPPING: {problem}; exiting without fixture teardown.\n")
        sys.stderr.flush()
        os._exit(3)
    pytest.fail(f"worker exceeded {JOIN_SECONDS}s; its backend was terminated and it stopped")


class WorkerContainmentError(RuntimeError):
    pass


def terminate_worker_backend(seen, disposable_database):
    """
    Terminates only B's backend: the same PID, start time, database and role, from a
    connection verified to be this session's disposable database; then checks it is gone.
    """
    pid, started, role = seen.get("pid"), seen.get("backend_start"), seen.get("role")
    if None in (pid, started, role):
        raise WorkerContainmentError("B's backend identity was never recorded")
    conn = psycopg.connect(
        **disposable_database.config.connect_kwargs(disposable_database.name), autocommit=True
    )
    try:
        verify_identity(conn, disposable_database)
        row = conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE pid = %s AND backend_start = %s AND datname = %s "
            "AND usename = %s AND usename = current_user",
            (pid, started, disposable_database.name, role),
        ).fetchone()
        if row is None or row[0] is not True:
            raise WorkerContainmentError(f"backend {pid} did not match B's identity")
        deadline = time.monotonic() + CONTAINMENT_SECONDS
        while conn.execute("SELECT 1 FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone():
            if time.monotonic() > deadline:
                raise WorkerContainmentError(f"backend {pid} still present after termination")
            time.sleep(POLL_SECONDS)
    finally:
        conn.close()


def wait_until_backend_gone(connect, pid):
    if pid is None:
        return False
    observer = connect(autocommit=True)
    deadline = time.monotonic() + OBSERVE_SECONDS
    try:
        while time.monotonic() < deadline:
            row = observer.execute("SELECT 1 FROM pg_stat_activity WHERE pid = %s", (pid,))
            if row.fetchone() is None:
                return True
            time.sleep(POLL_SECONDS)
        return False
    finally:
        observer.close()


def assert_blocking_evidence(
    evidence, statement_prefix, record_property, lock="20s", statement="40s"
):
    record_property(
        "blocking_evidence",
        {
            k: evidence.get(k)
            for k in (
                "a_pid",
                "b_pid",
                "blocked_by",
                "b_lock_timeout",
                "b_statement_timeout",
                "b_isolation",
                "b_closed",
            )
        },
    )
    assert evidence["a_pid"] in evidence["blocked_by"]
    assert evidence["database_matches"]
    assert evidence["b_query"].lstrip().upper().startswith(statement_prefix)
    assert evidence["b_lock_timeout"] == lock
    assert evidence["b_statement_timeout"] == statement
    assert evidence["b_closed"]


# --- appointment overlap ---------------------------------------------------------------


@pytest.fixture
def schedule(connect):
    conn = connect(autocommit=True)
    patient_id = conn.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        ("Riley", "Concurrent", "1979-08-21", "unknown"),
    ).fetchone()[0]
    provider_id = conn.execute(
        "INSERT INTO providers (first_name, last_name, specialty) VALUES (%s, %s, %s) RETURNING id",
        ("Casey", "Contention", "Neurology"),
    ).fetchone()[0]
    return patient_id, provider_id


def hold_appointment(patient_id, provider_id):
    def hold(cursor):
        cursor.execute(
            "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, reason) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                patient_id,
                provider_id,
                "2031-04-01T09:00:00-06:00",
                "2031-04-01T10:00:00-06:00",
                "held by transaction A",
            ),
        )

    return hold


def book_overlapping(patient_id, provider_id, engine):
    def operation():
        try:
            return appointment_service.create_appointment(
                AppointmentCreate(
                    patient_id=patient_id,
                    provider_id=provider_id,
                    starts_at="2031-04-01T09:30:00-06:00",
                    ends_at="2031-04-01T10:30:00-06:00",
                    reason="attempted by worker B",
                )
            )
        finally:
            engine.dispose()  # close B's pooled connection so its backend is seen to end

    return operation


def committed_reasons(connect, provider_id):
    conn = connect(autocommit=True)
    rows = conn.execute(
        "SELECT reason FROM appointments WHERE provider_id = %s ORDER BY id", (provider_id,)
    )
    return [r[0] for r in rows.fetchall()]


def test_overlapping_booking_waits_for_and_fails_after_a_commits(
    connect, schedule, monkeypatch, disposable_database, record_property, worker_engine
):
    patient_id, provider_id = schedule
    seen = observe_worker_transaction(monkeypatch, disposable_database)

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold_appointment(patient_id, provider_id),
        book_overlapping(patient_id, provider_id, worker_engine),
        "commit",
        disposable_database,
    )

    assert_blocking_evidence(
        evidence, "INSERT INTO APPOINTMENTS", record_property, lock="20s", statement="40s"
    )
    assert kind == "error"
    assert isinstance(value, sa_exc.IntegrityError)  # the engine's wrapper, psycopg's error inside
    assert isinstance(value.orig, errors.ExclusionViolation)
    assert value.orig.sqlstate == "23P01"
    assert value.orig.diag.constraint_name == "appointments_no_provider_overlap"
    assert committed_reasons(connect, provider_id) == ["held by transaction A"]


def test_overlapping_booking_waits_for_and_succeeds_after_a_rolls_back(
    connect, schedule, monkeypatch, disposable_database, record_property, worker_engine
):
    patient_id, provider_id = schedule
    seen = observe_worker_transaction(monkeypatch, disposable_database)

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold_appointment(patient_id, provider_id),
        book_overlapping(patient_id, provider_id, worker_engine),
        "rollback",
        disposable_database,
    )

    assert_blocking_evidence(
        evidence, "INSERT INTO APPOINTMENTS", record_property, lock="20s", statement="40s"
    )
    assert kind == "ok", value
    assert value["status"] == "scheduled"
    assert committed_reasons(connect, provider_id) == ["attempted by worker B"]


# --- HL7 duplicate control ID ------------------------------------------------------------


def observe_hl7_worker(monkeypatch, disposable_database, engine):
    """observe_worker_transaction for hl7_service; B's engine is disposed after each block."""
    seen = observe_worker_transaction(monkeypatch, disposable_database, hl7_service)
    observed = hl7_service.write_transaction

    @contextmanager
    def observed_then_disposed():
        try:
            with observed() as conn:
                yield conn
        finally:
            engine.dispose()  # close B's pooled connection so its backend is seen to end

    monkeypatch.setattr(hl7_service, "write_transaction", observed_then_disposed)
    return seen


MRN_SYSTEM = STAND_IN_SYSTEM
MESSAGE = (
    "MSH|^~\\&|SYN_CONC|SYN_FAC|MEDIBRIDGE|MEDIBRIDGE|20311106120000||ADT^A04|SYN-CONC-0001|P|2.5\r"
    "EVN|A04|20311106120000\r"
    "PID|1||SYN-CONC-123^^^SYN_FAC^MR||Concurrent^Quinn||19900101|U"
)


def test_duplicate_hl7_control_id_waits_and_is_reported_as_duplicate(
    connect, monkeypatch, disposable_database, record_property, worker_engine
):
    """
    A uses direct SQL to hold the same writes the first message would make (tracking row,
    patient, MRN identifier) without committing. B is the real `register_patient_from_hl7`.
    """
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)

    def hold(cursor):
        cursor.execute(
            "INSERT INTO hl7_messages (sending_application, sending_facility, "
            "message_control_id, message_type, payload_sha256) VALUES (%s, %s, %s, %s, %s)",
            ("SYN_CONC", "SYN_FAC", "SYN-CONC-0001", "ADT^A04", message_digest(MESSAGE)),
        )
        cursor.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            ("Quinn", "Concurrent", "1990-01-01", "unknown"),
        )
        patient_id = cursor.fetchone()[0]
        cursor.execute(
            "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
            (patient_id, MRN_SYSTEM, "SYN-CONC-123"),
        )

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold,
        lambda: hl7_service.register_patient_from_hl7(MESSAGE),
        "commit",
        disposable_database,
    )

    assert_blocking_evidence(evidence, "INSERT INTO HL7_MESSAGES", record_property)
    assert kind == "ok", value
    assert value == {
        "status": "duplicate",
        "mrn": "SYN-CONC-123",
        "message_control_id": "SYN-CONC-0001",
    }
    conn = connect(autocommit=True)
    counts = conn.execute(
        "SELECT (SELECT count(*) FROM hl7_messages), (SELECT count(*) FROM patients), "
        "(SELECT count(*) FROM patient_identifiers WHERE value = %s)",
        ("SYN-CONC-123",),
    ).fetchone()
    assert counts == (1, 1, 1)


def test_duplicate_hl7_control_id_waits_and_is_processed_after_a_rolls_back(
    connect, monkeypatch, disposable_database, record_property, worker_engine
):
    """A holds the first message's writes and rolls back: B then processes the message."""
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)
    held = {}

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold_first_registration(held, "SYN-CONC-0001", "SYN-CONC-123"),
        lambda: hl7_service.register_patient_from_hl7(MESSAGE),
        "rollback",
        disposable_database,
    )

    assert_blocking_evidence(evidence, "INSERT INTO HL7_MESSAGES", record_property)
    assert kind == "ok", value
    assert value["status"] == "created"
    conn = connect(autocommit=True)
    assert conn.execute(
        "SELECT p.id, pi.value, m.message_control_id FROM patients p "
        "JOIN patient_identifiers pi ON pi.patient_id = p.id CROSS JOIN hl7_messages m"
    ).fetchall() == [(value["patient_id"], "SYN-CONC-123", "SYN-CONC-0001")]


# --- HL7 same MRN, different control IDs ----------------------------------------------

# The recovery in hl7_service re-reads the MRN after the savepoint rollback and relies on
# READ COMMITTED to see the winner. These tests assert that B really ran at that level.
EXPECTED_ISOLATION = "read committed"


def registration(control_id, mrn):
    return (
        f"MSH|^~\\&|SYN_CONC|SYN_FAC|MEDIBRIDGE|MEDIBRIDGE|20311106120000||ADT^A04|{control_id}|P|2.5\r"
        "EVN|A04|20311106120000\r"
        f"PID|1||{mrn}^^^SYN_FAC^MR||Concurrent^Morgan||19880412|F"
    )


def hold_first_registration(held, control_id, mrn):
    """A's uncommitted writes for a first ADT^A04: tracking row, patient, MRN identifier."""

    def hold(cursor):
        cursor.execute(
            "INSERT INTO hl7_messages "
            "(sending_application, sending_facility, message_control_id, message_type) "
            "VALUES (%s, %s, %s, %s)",
            ("SYN_CONC", "SYN_FAC", control_id, "ADT^A04"),
        )
        cursor.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            ("Morgan", "Concurrent", "1988-04-12", "female"),
        )
        held["patient_id"] = cursor.fetchone()[0]
        cursor.execute(
            "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
            (held["patient_id"], MRN_SYSTEM, mrn),
        )

    return hold


def assert_one_patient_and_both_messages(connect, mrn, control_ids):
    conn = connect(autocommit=True)
    assert conn.execute(
        "SELECT (SELECT count(*) FROM patients), "
        "(SELECT count(*) FROM patient_identifiers WHERE value = %s)",
        (mrn,),
    ).fetchone() == (1, 1)
    tracked = conn.execute(
        "SELECT message_control_id FROM hl7_messages ORDER BY message_control_id"
    ).fetchall()
    assert [row[0] for row in tracked] == sorted(control_ids)
    return conn


def test_concurrent_registrations_of_the_same_mrn_converge_on_one_patient(
    connect, monkeypatch, disposable_database, record_property, worker_engine
):
    """
    A (direct SQL) holds the writes of a first ADT^A04 for MRN SYN-CONC-777 under control
    ID SYN-CONC-A. B is the real register_patient_from_hl7 for the same MRN under a
    different control ID, so its tracking insert succeeds and it blocks on the identifier.
    After A commits, B must report the existing patient instead of failing.
    """
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)
    held = {}

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold_first_registration(held, "SYN-CONC-A", "SYN-CONC-777"),
        lambda: hl7_service.register_patient_from_hl7(registration("SYN-CONC-B", "SYN-CONC-777")),
        "commit",
        disposable_database,
    )

    assert_blocking_evidence(evidence, "INSERT INTO PATIENT_IDENTIFIERS", record_property)
    assert evidence["b_isolation"] == EXPECTED_ISOLATION
    assert kind == "ok", value
    assert value == {
        "status": "already_exists",
        "patient_id": held["patient_id"],
        "mrn": "SYN-CONC-777",
    }
    conn = assert_one_patient_and_both_messages(
        connect, "SYN-CONC-777", ["SYN-CONC-A", "SYN-CONC-B"]
    )

    # Both processed control IDs are now replays.
    for control_id in ("SYN-CONC-A", "SYN-CONC-B"):
        replay = hl7_service.register_patient_from_hl7(registration(control_id, "SYN-CONC-777"))
        assert replay["status"] == "duplicate"
    assert conn.execute("SELECT count(*) FROM hl7_messages").fetchone()[0] == 2


def test_a_registration_blocked_by_a_rolled_back_registration_creates_the_patient(
    connect, monkeypatch, disposable_database, record_property, worker_engine
):
    """A holds a first registration of the MRN and rolls back: B creates the patient."""
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)
    held = {}

    (kind, value), evidence = run_race(
        connect,
        seen,
        hold_first_registration(held, "SYN-CONC-A", "SYN-CONC-888"),
        lambda: hl7_service.register_patient_from_hl7(registration("SYN-CONC-B", "SYN-CONC-888")),
        "rollback",
        disposable_database,
    )

    assert_blocking_evidence(evidence, "INSERT INTO PATIENT_IDENTIFIERS", record_property)
    assert kind == "ok", value
    assert value["status"] == "created"
    assert value["patient_id"] != held["patient_id"]
    conn = connect(autocommit=True)
    assert conn.execute(
        "SELECT p.id, pi.value FROM patients p JOIN patient_identifiers pi ON pi.patient_id = p.id"
    ).fetchall() == [(value["patient_id"], "SYN-CONC-888")]
    tracked = conn.execute("SELECT message_control_id FROM hl7_messages").fetchall()
    assert [row[0] for row in tracked] == ["SYN-CONC-B"]


def test_an_a08_waits_for_a_concurrent_update_of_the_same_patient(
    connect, monkeypatch, disposable_database, record_property, worker_engine
):
    """A updates the patient without committing; B's A08 waits, then applies after A."""
    setup = connect(autocommit=True)
    patient_id = setup.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Morgan', 'Concurrent', '1988-04-12', 'female') RETURNING id"
    ).fetchone()[0]
    setup.execute(
        "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
        (patient_id, MRN_SYSTEM, "SYN-CONC-999"),
    )
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)

    def hold(cursor):
        cursor.execute("UPDATE patients SET last_name = 'HeldByA' WHERE id = %s", (patient_id,))

    update = registration("SYN-CONC-U", "SYN-CONC-999").replace("ADT^A04", "ADT^A08")
    (kind, value), evidence = run_race(
        connect,
        seen,
        hold,
        lambda: hl7_service.update_patient_from_hl7(update.replace("EVN|A04", "EVN|A08")),
        "commit",
        disposable_database,
    )

    # The A08 first takes the patient row lock (SELECT ... FOR UPDATE) before it updates.
    assert_blocking_evidence(evidence, "SELECT PATIENTS", record_property)
    assert "FOR UPDATE" in evidence["b_query"].upper()
    assert kind == "ok", value
    assert value == {"status": "updated", "patient_id": patient_id, "mrn": "SYN-CONC-999"}
    conn = connect(autocommit=True)
    assert conn.execute(
        "SELECT last_name, gender FROM patients WHERE id = %s", (patient_id,)
    ).fetchone() == ("Concurrent", "female")  # B's values, applied after A committed
    tracked = conn.execute("SELECT message_control_id FROM hl7_messages").fetchall()
    assert [row[0] for row in tracked] == ["SYN-CONC-U"]


@pytest.fixture
def hl7_client():
    """A TestClient whose caller holds patients:write, as a real users row (audit actor)."""
    import secrets
    from uuid import uuid4

    from fastapi.testclient import TestClient

    from auth_dependencies import get_current_user
    from main import app
    from user_service import create_user

    user = create_user(
        username=f"synthetic.hl7.{uuid4().hex[:12]}",
        email=f"hl7.{uuid4().hex[:12]}@example.org",
        password=secrets.token_urlsafe(24),
        role="admin",
    )
    original = app.dependency_overrides.copy()
    app.dependency_overrides[get_current_user] = lambda: {
        key: user[key] for key in ("id", "username", "email", "role", "is_active")
    }
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


@pytest.mark.parametrize("accept", ["application/json", "application/hl7-v2"])
def test_concurrent_same_mrn_registration_over_http(
    accept, connect, monkeypatch, disposable_database, record_property, hl7_client, worker_engine
):
    """
    Real concurrent HTTP path: B is a POST /hl7/adt request through the real route and
    service, blocked by A's uncommitted registration of the same MRN. After A commits, the
    recovered result must keep the response contract of the sequential already_exists
    case: 200 with the JSON result, or an AA acknowledgment for B's own control ID.
    """
    seen = observe_hl7_worker(monkeypatch, disposable_database, worker_engine)
    held = {}
    message = registration("SYN-HTTP-B", "SYN-HTTP-555")

    (kind, response), evidence = run_race(
        connect,
        seen,
        hold_first_registration(held, "SYN-HTTP-A", "SYN-HTTP-555"),
        lambda: hl7_client.post(
            "/hl7/adt", content=message, headers={"Content-Type": "text/plain", "Accept": accept}
        ),
        "commit",
        disposable_database,
    )

    assert_blocking_evidence(evidence, "INSERT INTO PATIENT_IDENTIFIERS", record_property)
    assert evidence["b_isolation"] == EXPECTED_ISOLATION
    assert kind == "ok", response
    assert response.status_code == 200, response.text
    if accept == "application/json":
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {
            "status": "already_exists",
            "patient_id": held["patient_id"],
            "mrn": "SYN-HTTP-555",
        }
    else:
        assert response.headers["content-type"].startswith("application/hl7-v2")
        msh, msa = response.text.rstrip("\r").split("\r")
        assert msh.split("|")[8] == "ACK^A04"
        assert msa == "MSA|AA|SYN-HTTP-B"
    assert_one_patient_and_both_messages(connect, "SYN-HTTP-555", ["SYN-HTTP-A", "SYN-HTTP-B"])
