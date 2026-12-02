"""
REST patient writes (create, update, delete) and their success audit events, against this
session's disposable database.

The contract tests have fixed expectations and were run against the previous
database.get_connection() implementation before the change: response status codes and
bodies, the persisted patient rows and identifier cascade read back on an independent
connection, exactly one success audit event per successful write (action, resource,
actor, outcome, details), no audit event for rejected writes (missing patient, patient
with appointments), a real audit-insert failure (an actor id that is not a user)
rolling the patient change back with a plain 500, and a delete racing an uncommitted
booking of the same patient. The remaining tests cover what the move adds: each write and
its audit event in one managed read-write transaction on one connection, the lock
timeout, and pool recovery.
"""

import threading
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from sqlalchemy import exc as sa_exc

import db_engine
import main
import routers.patients
from auth_dependencies import get_current_user
from db_errors import sqlstate
from tests.pg_helpers import verified_connection, verified_engine, wait_until

PATIENT = {
    "first_name": "Morgan",
    "last_name": "Synthetic",
    "date_of_birth": "1972-07-09",
    "gender": "male",
}
REST_KEYS = ["id", "first_name", "last_name", "date_of_birth", "gender"]
NOT_FOUND = {"detail": "Patient not found"}
HAS_APPOINTMENTS = {"detail": "Patient has appointments and cannot be deleted."}
MRN = "https://medibridge.example.org/mrn"


# --- fixtures and helpers ----------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def actor(direct):
    return direct.execute(
        "INSERT INTO users (username, email, password_hash, role) "
        "VALUES ('synthetic.writer', 'writer@example.org', 'not-a-real-hash', 'admin') RETURNING id"
    ).fetchone()[0]


def as_user(user_id):
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id,
        "username": "synthetic.writer",
        "email": "writer@example.org",
        "role": "admin",
        "is_active": True,
    }
    return previous


@pytest.fixture
def client(actor):
    previous = as_user(actor)
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@contextmanager
def _engine(disposable_database, monkeypatch, *, statement, lock):
    with verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS="5",
        DB_STATEMENT_TIMEOUT_SECONDS=statement,
        DB_LOCK_TIMEOUT_SECONDS=lock,
    ) as test_engine:
        monkeypatch.setattr(db_engine, "_engine", test_engine)
        yield test_engine


@pytest.fixture
def engine(disposable_database, monkeypatch):
    with _engine(disposable_database, monkeypatch, statement="2", lock="1") as test_engine:
        yield test_engine


@pytest.fixture
def waiting_engine(disposable_database, monkeypatch):
    with _engine(disposable_database, monkeypatch, statement="30", lock="20") as test_engine:
        yield test_engine


def patient_row(direct, patient_id):
    return direct.execute(
        "SELECT first_name, last_name, date_of_birth::text, gender FROM patients WHERE id = %s",
        (patient_id,),
    ).fetchone()


def audit_rows(direct):
    return direct.execute(
        "SELECT user_id, action, resource_type, resource_id, outcome, details "
        "FROM audit_logs ORDER BY id"
    ).fetchall()


def identifiers(direct, patient_id):
    return direct.execute(
        "SELECT system, value FROM patient_identifiers WHERE patient_id = %s ORDER BY id",
        (patient_id,),
    ).fetchall()


def seed_patient(direct, last_name="Seeded", mrn="SYN-M11-001"):
    patient_id = direct.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Morgan', %s, '1972-07-09', 'male') RETURNING id",
        (last_name,),
    ).fetchone()[0]
    direct.execute(
        "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
        (patient_id, MRN, mrn),
    )
    return patient_id


def book(direct, patient_id):
    provider = direct.execute(
        "INSERT INTO providers (first_name, last_name, specialty) "
        "VALUES ('Cy', 'Synthetic', 'Testing') RETURNING id"
    ).fetchone()[0]
    direct.execute(
        "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at) "
        "VALUES (%s, %s, '2031-03-03T09:00:00Z', '2031-03-03T09:30:00Z')",
        (patient_id, provider),
    )


# --- contract: successful writes and their audit events -------------------------------------


def test_create_returns_the_patient_and_records_one_success_audit_event(client, direct, actor):
    response = client.post("/patients", json=PATIENT)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == REST_KEYS
    assert body == {"id": body["id"], **PATIENT}
    assert patient_row(direct, body["id"]) == ("Morgan", "Synthetic", "1972-07-09", "male")
    assert audit_rows(direct) == [
        (actor, "patient.create", "patient", str(body["id"]), "success", {"source": "api"})
    ]


def test_update_changes_the_patient_and_records_one_success_audit_event(client, direct, actor):
    patient_id = seed_patient(direct)

    response = client.put(f"/patients/{patient_id}", json={**PATIENT, "first_name": "Riley"})

    assert response.status_code == 200
    assert response.json() == {"id": patient_id, **PATIENT, "first_name": "Riley"}
    assert patient_row(direct, patient_id) == ("Riley", "Synthetic", "1972-07-09", "male")
    assert identifiers(direct, patient_id) == [(MRN, "SYN-M11-001")]  # untouched
    assert audit_rows(direct) == [
        (actor, "patient.update", "patient", str(patient_id), "success", None)
    ]


def test_delete_removes_the_patient_and_its_identifiers_and_records_one_audit_event(
    client, direct, actor
):
    patient_id = seed_patient(direct)

    response = client.delete(f"/patients/{patient_id}")

    assert (response.status_code, response.content) == (204, b"")
    assert patient_row(direct, patient_id) is None
    assert identifiers(direct, patient_id) == []  # the cascade, in the same statement
    assert audit_rows(direct) == [
        (actor, "patient.delete", "patient", str(patient_id), "success", None)
    ]


# --- contract: rejected writes leave no success audit event ----------------------------------


@pytest.mark.parametrize("method", ["put", "delete"])
def test_a_missing_patient_is_404_with_no_audit_event(client, direct, method):
    seed_patient(direct)
    call = getattr(client, method)
    response = (
        call("/patients/999999", json=PATIENT) if method == "put" else call("/patients/999999")
    )

    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert audit_rows(direct) == []


def test_deleting_a_patient_with_appointments_is_409_and_changes_nothing(client, direct):
    patient_id = seed_patient(direct)
    book(direct, patient_id)

    response = client.delete(f"/patients/{patient_id}")

    assert (response.status_code, response.json()) == (409, HAS_APPOINTMENTS)
    assert patient_row(direct, patient_id) is not None
    assert identifiers(direct, patient_id) == [(MRN, "SYN-M11-001")]
    assert audit_rows(direct) == []


# --- contract: a real audit failure rolls the patient change back ---------------------------


@pytest.mark.parametrize("operation", ["create", "update", "delete"])
def test_a_failing_audit_insert_rolls_back_the_patient_change(direct, operation):
    """The actor id is not a user: the audit row violates its foreign key in PostgreSQL."""
    patient_id = seed_patient(direct)
    previous = as_user(999_999)
    try:
        failing = TestClient(main.app, raise_server_exceptions=False)
        if operation == "create":
            response = failing.post("/patients", json={**PATIENT, "last_name": "Rollback"})
        elif operation == "update":
            response = failing.put(
                f"/patients/{patient_id}", json={**PATIENT, "first_name": "Rollback"}
            )
        else:
            response = failing.delete(f"/patients/{patient_id}")
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)

    assert (response.status_code, response.text) == (500, "Internal Server Error")
    assert (
        direct.execute("SELECT count(*) FROM patients WHERE last_name = 'Rollback'").fetchone()[0]
        == 0
    )
    assert patient_row(direct, patient_id) == ("Morgan", "Seeded", "1972-07-09", "male")
    assert identifiers(direct, patient_id) == [(MRN, "SYN-M11-001")]
    assert audit_rows(direct) == []


# --- contract: a delete racing an uncommitted booking ---------------------------------------


@contextmanager
def holding(disposable_database, sql, params=()):
    with verified_connection(disposable_database) as holder:
        holder.autocommit = False
        holder.execute("SET idle_in_transaction_session_timeout = '20s'")  # server-side bound
        holder.execute(sql, params)
        yield holder


def blocked_by(direct, holder) -> bool:
    count = direct.execute(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND %s = ANY(pg_blocking_pids(pid))",
        (holder.info.backend_pid,),
    ).fetchone()[0]
    return count > 0


@pytest.mark.parametrize("holder_ends", ["commit", "rollback"])
def test_a_delete_waits_for_a_concurrent_booking_of_the_same_patient(
    disposable_database, waiting_engine, client, direct, actor, holder_ends
):
    patient_id = seed_patient(direct)
    provider = direct.execute(
        "INSERT INTO providers (first_name, last_name, specialty) "
        "VALUES ('Di', 'Synthetic', 'Testing') RETURNING id"
    ).fetchone()[0]
    booking = (
        "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at) "
        "VALUES (%s, %s, '2031-03-04T09:00:00Z', '2031-03-04T09:30:00Z')"
    )
    outcome, thread = {}, None
    try:
        with holding(disposable_database, booking, (patient_id, provider)) as holder:
            thread = threading.Thread(
                target=lambda: outcome.update(response=client.delete(f"/patients/{patient_id}")),
                daemon=True,
            )
            thread.start()
            assert wait_until(lambda: blocked_by(direct, holder))
            getattr(holder, holder_ends)()
    finally:
        if thread is not None:
            thread.join(timeout=60)
    assert not thread.is_alive(), "the worker did not finish"

    response = outcome["response"]
    if holder_ends == "commit":
        assert (response.status_code, response.json()) == (409, HAS_APPOINTMENTS)
        assert patient_row(direct, patient_id) is not None
        assert audit_rows(direct) == []
    else:
        assert response.status_code == 204
        assert patient_row(direct, patient_id) is None
        assert [r[1] for r in audit_rows(direct)] == ["patient.delete"]


# --- the move: one managed transaction per write, audit on the same connection ----------------


def observe(monkeypatch):
    """Records each write block's settings and the connection the audit event used."""
    real_block, real_audit = routers.patients.write_transaction, routers.patients.log_audit_event
    seen = {"blocks": [], "audit_on_block_connection": []}

    @contextmanager
    def observed():
        with real_block() as conn:
            seen["blocks"].append(
                tuple(
                    conn.exec_driver_sql(f"SHOW {s}").scalar_one()
                    for s in ("transaction_read_only", "statement_timeout", "lock_timeout")
                )
            )
            seen["current"] = conn
            yield conn

    def observed_audit(**kwargs):
        seen["audit_on_block_connection"].append(
            kwargs.get("connection") is seen.get("current") and seen["current"].in_transaction()
        )
        return real_audit(**kwargs)

    monkeypatch.setattr(routers.patients, "write_transaction", observed)
    monkeypatch.setattr(routers.patients, "log_audit_event", observed_audit)
    return seen


def test_each_write_and_its_audit_event_share_one_managed_transaction(
    monkeypatch, engine, client, direct
):
    seen = observe(monkeypatch)

    created = client.post("/patients", json=PATIENT).json()
    client.put(f"/patients/{created['id']}", json={**PATIENT, "first_name": "Riley"})
    client.put("/patients/999999", json=PATIENT)
    client.delete(f"/patients/{created['id']}")

    assert seen["blocks"] == [("off", "2s", "1s")] * 4
    assert seen["audit_on_block_connection"] == [True, True, True]  # none for the 404
    assert engine.pool.checkedout() == 0


def test_a_write_waiting_too_long_for_a_lock_is_a_plain_500_and_changes_nothing(
    monkeypatch, disposable_database, engine, client, direct
):
    patient_id = seed_patient(direct)
    real = routers.patients.write_transaction
    escaped = []

    @contextmanager
    def recording():
        try:
            with real() as conn:
                yield conn
        except BaseException as exc:
            escaped.append(exc)
            raise

    monkeypatch.setattr(routers.patients, "write_transaction", recording)
    for request in (
        lambda: client.put(f"/patients/{patient_id}", json={**PATIENT, "first_name": "Late"}),
        lambda: client.delete(f"/patients/{patient_id}"),
    ):
        with verified_connection(disposable_database) as holder:
            holder.autocommit = False
            holder.execute("SET idle_in_transaction_session_timeout = '5s'")
            holder.execute("SELECT id FROM patients WHERE id = %s FOR UPDATE", (patient_id,))
            started = time.monotonic()
            response = request()
            waited = time.monotonic() - started
            holder.rollback()

        assert (response.status_code, response.text) == (500, "Internal Server Error")
        failure = escaped.pop()
        assert isinstance(failure, sa_exc.OperationalError)
        assert isinstance(failure.orig, errors.LockNotAvailable)
        assert sqlstate(failure) == "55P03"
        assert 0.8 <= waited < 4
        assert patient_row(direct, patient_id) == ("Morgan", "Seeded", "1972-07-09", "male")
        assert audit_rows(direct) == []
        assert engine.pool.checkedout() == 0

    assert client.put(f"/patients/{patient_id}", json=PATIENT).status_code == 200  # recovered
