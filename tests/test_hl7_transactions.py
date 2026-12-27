"""
HL7 ADT intake (A04 registration, A08 update) and its database transactions, against this
session's disposable database.

The contract tests have fixed expectations and were run against the previous
database.get_connection() implementation before the change: JSON results and ACK/NACK
responses, the persisted patient, MRN identifier and message tracking rows read back on an
independent connection, duplicate and already-registered replays, a rejected A08 for an
unknown MRN, real PostgreSQL failures while tracking the message, inserting or updating the
patient and inserting the identifier (each rolling back everything, the tracking row
included, so the same control ID can be sent again), a real failure at commit, and no audit
events. The remaining tests cover what the move adds: every operation in one managed
read-write transaction on the shared engine, the lock timeout and pool recovery, and the
read-only tracking lookup.
"""

import secrets
import time
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from sqlalchemy import exc as sa_exc

import db_engine
import hl7_service
import hl7_tracking
import main
from auth_dependencies import get_current_user
from db_errors import sqlstate
from tests.conftest import STAND_IN_SYSTEM
from tests.pg_helpers import verified_connection, verified_engine
from user_service import create_user

MRN_SYSTEM = STAND_IN_SYSTEM
APP, FACILITY = "SYN_M12", "SYN_FAC"
AE_TEXT = "Internal application processing error"


def adt(event, control_id, mrn="SYN-M12-001", last="Synthetic", first="Avery", sex="F"):
    return (
        f"MSH|^~\\&|{APP}|{FACILITY}|MEDIBRIDGE|MEDIBRIDGE|20311201120000||ADT^{event}|"
        f"{control_id}|P|2.5\r"
        f"EVN|{event}|20311201120000\r"
        f"PID|1||{mrn}^^^{FACILITY}^MR||{last}^{first}||19840315|{sex}"
    )


# --- fixtures and helpers ----------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def client(disposable_database):
    # A real users row: each accepted write is audited with this user as the actor.
    user = create_user(
        username=f"synthetic.hl7.{uuid4().hex[:12]}",
        email=f"hl7.{uuid4().hex[:12]}@example.org",
        password=secrets.token_urlsafe(24),
        role="admin",
    )
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        key: user[key] for key in ("id", "username", "email", "role", "is_active")
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


def post(client, message, ack=False):
    accept = "application/hl7-v2" if ack else "application/json"
    return client.post(
        "/hl7/adt", content=message, headers={"Content-Type": "text/plain", "Accept": accept}
    )


def msa(response):
    """The MSA segment of an ACK, after checking the ACK's shape."""
    assert response.headers["content-type"].startswith("application/hl7-v2")
    msh, segment = response.text.rstrip("\r").split("\r")
    assert msh.startswith(f"MSH|^~\\&|MediBridge|Integration|{APP}|{FACILITY}|")
    return segment


def state(direct):
    """Every patient, identifier and tracking row, and the audit row count."""
    return (
        direct.execute(
            "SELECT id, first_name, last_name, date_of_birth::text, gender "
            "FROM patients ORDER BY id"
        ).fetchall(),
        direct.execute(
            "SELECT patient_id, system, value FROM patient_identifiers ORDER BY id"
        ).fetchall(),
        direct.execute(
            "SELECT sending_application, sending_facility, message_control_id, message_type, "
            "status FROM hl7_messages ORDER BY id"
        ).fetchall(),
        direct.execute("SELECT count(*) FROM audit_logs").fetchone()[0],
    )


def seed(direct, mrn="SYN-M12-001"):
    patient_id = direct.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Avery', 'Synthetic', '1984-03-15', 'female') RETURNING id"
    ).fetchone()[0]
    direct.execute(
        "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
        (patient_id, MRN_SYSTEM, mrn),
    )
    return patient_id


def tracked(control_id, event):
    return (APP, FACILITY, control_id, f"ADT^{event}", "processed")


# --- contract: successful registration and update -----------------------------------------


def test_a04_registers_the_patient_its_mrn_and_the_message(client, direct):
    response = post(client, adt("A04", "SYN-1"))

    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "created", "patient_id": body["patient_id"], "mrn": "SYN-M12-001"}
    patient_id = body["patient_id"]
    assert state(direct) == (
        [(patient_id, "Avery", "Synthetic", "1984-03-15", "female")],
        [(patient_id, MRN_SYSTEM, "SYN-M12-001")],
        [tracked("SYN-1", "A04")],
        1,  # one patient.create event, in the same transaction as the registration
    )


def test_a04_with_an_ack_requested_is_accepted_after_commit(client, direct):
    response = post(client, adt("A04", "SYN-2"), ack=True)

    assert response.status_code == 200
    assert msa(response) == "MSA|AA|SYN-2"
    assert response.text.split("|")[8] == "ACK^A04"
    patients, identifiers, messages, audits = state(direct)
    assert (len(patients), identifiers[0][2], messages, audits) == (
        1,
        "SYN-M12-001",
        [tracked("SYN-2", "A04")],
        1,  # one patient.create event
    )


def test_a08_updates_the_patient_and_keeps_its_mrn(client, direct):
    patient_id = seed(direct)

    response = post(client, adt("A08", "SYN-3", last="Renamed", sex="M"))

    assert response.status_code == 200
    assert response.json() == {"status": "updated", "patient_id": patient_id, "mrn": "SYN-M12-001"}
    assert state(direct) == (
        [(patient_id, "Avery", "Renamed", "1984-03-15", "male")],
        [(patient_id, MRN_SYSTEM, "SYN-M12-001")],
        [tracked("SYN-3", "A08")],
        1,  # one patient.update event for the changed name
    )
    assert msa(post(client, adt("A08", "SYN-3b"), ack=True)) == "MSA|AA|SYN-3b"


# --- contract: duplicates and replays -------------------------------------------------------


@pytest.mark.parametrize("ack", [False, True])
def test_a_replayed_a04_is_a_duplicate_and_changes_nothing(client, direct, ack):
    first = post(client, adt("A04", "SYN-4")).json()
    before = state(direct)

    replay = post(client, adt("A04", "SYN-4"), ack=ack)

    assert replay.status_code == 200
    if ack:
        assert msa(replay) == "MSA|AA|SYN-4"
    else:
        assert replay.json() == {
            "status": "duplicate",
            "mrn": "SYN-M12-001",
            "message_control_id": "SYN-4",
        }
    assert state(direct) == before
    assert before[0][0][0] == first["patient_id"]


def test_a_replayed_a08_is_a_duplicate_and_is_not_applied_again(client, direct):
    patient_id = seed(direct)
    assert post(client, adt("A08", "SYN-5", last="Once")).json()["status"] == "updated"
    direct.execute("UPDATE patients SET last_name = 'ChangedSince' WHERE id = %s", (patient_id,))
    before = state(direct)

    replay = post(client, adt("A08", "SYN-5", last="Once"))

    assert replay.json() == {
        "status": "duplicate",
        "mrn": "SYN-M12-001",
        "message_control_id": "SYN-5",
    }
    assert state(direct) == before  # still ChangedSince


def test_an_a04_for_a_registered_mrn_reports_the_patient_and_tracks_the_message(client, direct):
    patient_id = seed(direct)

    response = post(client, adt("A04", "SYN-6", last="Ignored"))

    assert response.json() == {
        "status": "already_exists",
        "patient_id": patient_id,
        "mrn": "SYN-M12-001",
    }
    assert state(direct) == (
        [(patient_id, "Avery", "Synthetic", "1984-03-15", "female")],  # not updated
        [(patient_id, MRN_SYSTEM, "SYN-M12-001")],
        [tracked("SYN-6", "A04")],  # committed: a replay of SYN-6 is a duplicate
        0,
    )
    assert post(client, adt("A04", "SYN-6", last="Ignored")).json()["status"] == "duplicate"


# --- contract: a rejected A08 leaves nothing behind ------------------------------------------


@pytest.mark.parametrize("ack", [False, True])
def test_an_a08_for_an_unknown_mrn_is_rejected_and_its_control_id_stays_usable(client, direct, ack):
    response = post(client, adt("A08", "SYN-7"), ack=ack)

    assert response.status_code == 400
    if ack:
        assert msa(response) == "MSA|AR|SYN-7|Cannot update patient: MRN not found."
    else:
        assert response.json() == {"detail": "Cannot update patient: MRN not found."}
    assert state(direct) == ([], [], [], 0)

    patient_id = seed(direct)
    assert post(client, adt("A08", "SYN-7")).json() == {
        "status": "updated",
        "patient_id": patient_id,
        "mrn": "SYN-M12-001",
    }


def test_an_invalid_message_is_rejected_before_any_database_work(client, direct):
    response = post(client, adt("A04", "SYN-8").replace("19840315", "19841345"), ack=True)

    assert response.status_code == 400
    assert msa(response).startswith("MSA|AR|SYN-8|PID segment must contain a valid date of birth")
    assert state(direct) == ([], [], [], 0)


# --- contract: real database failures roll everything back ----------------------------------

# Each failure is injected by a trigger that raises in PostgreSQL: the parser refuses values the
# columns could not hold, so no message content can reach the database and fail there.
FAILURES = {
    # The first statement (the tracking insert) fails.
    "tracking": ("A04", "INSERT", "hl7_messages"),
    # The patient insert fails after the tracking insert.
    "patient-insert": ("A04", "INSERT", "patients"),
    # The identifier insert fails after the patient insert.
    "identifier-insert": ("A04", "INSERT", "patient_identifiers"),
    # The patient update fails after the tracking insert.
    "patient-update": ("A08", "UPDATE", "patients"),
}


@contextmanager
def failing_statement(direct, disposable_database, operation, table_name):
    direct.execute(f"""
        CREATE FUNCTION syn_m12_fail() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'synthetic failure';
        END $$;
        CREATE TRIGGER syn_m12_fail BEFORE {operation} ON {table_name}
            FOR EACH ROW EXECUTE FUNCTION syn_m12_fail();
    """)
    try:
        yield
    finally:
        with verified_connection(disposable_database) as cleanup:
            cleanup.execute(f"DROP TRIGGER IF EXISTS syn_m12_fail ON {table_name}")
            cleanup.execute("DROP FUNCTION IF EXISTS syn_m12_fail()")


@pytest.mark.parametrize("ack", [False, True])
@pytest.mark.parametrize("failure", list(FAILURES))
def test_a_database_failure_rolls_back_everything_and_is_an_application_error(
    client, direct, disposable_database, failure, ack
):
    event, operation, table_name = FAILURES[failure]
    overrides = {}
    if event == "A08":
        seed(direct)
        overrides = {"last": "Changed"}
    before = state(direct)

    with failing_statement(direct, disposable_database, operation, table_name):
        response = post(client, adt(event, "SYN-9", **overrides), ack=ack)

    assert response.status_code == 500
    if ack:
        assert msa(response) == f"MSA|AE|SYN-9|{AE_TEXT}"
    else:
        assert response.text == "Internal Server Error"
    assert "SYN-M12" not in response.text  # no MRN
    assert "Changed" not in response.text  # no patient data
    assert state(direct) == before  # the tracking row too

    # The same control ID, sent again once the fault is gone, is processed.
    retry = post(client, adt(event, "SYN-9", **overrides)).json()
    assert retry["status"] == ("created" if event == "A04" else "updated")


DEFERRED_FAILURE = """
CREATE FUNCTION syn_m12_fail_at_commit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'synthetic failure at commit';
END $$;
CREATE CONSTRAINT TRIGGER syn_m12_fail_at_commit AFTER INSERT ON hl7_messages
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION syn_m12_fail_at_commit();
"""
DROP_DEFERRED_FAILURE = """
DROP TRIGGER IF EXISTS syn_m12_fail_at_commit ON hl7_messages;
DROP FUNCTION IF EXISTS syn_m12_fail_at_commit();
"""


@contextmanager
def failing_commit(direct, disposable_database):
    """
    A deferred trigger: every statement succeeds and the COMMIT itself fails. It is dropped
    on a fresh verified connection, so a broken `direct` cannot leave it behind.
    """
    direct.execute(DEFERRED_FAILURE)
    try:
        yield
    finally:
        with verified_connection(disposable_database) as cleanup:
            cleanup.execute(DROP_DEFERRED_FAILURE)


@pytest.mark.parametrize("ack", [False, True])
def test_a_failed_commit_is_never_acknowledged_as_success_or_as_a_rejection(
    client, direct, disposable_database, ack
):
    with failing_commit(direct, disposable_database):
        response = post(client, adt("A04", "SYN-10"), ack=ack)

    assert response.status_code == 500
    if ack:
        assert msa(response) == f"MSA|AE|SYN-10|{AE_TEXT}"
    else:
        assert response.text == "Internal Server Error"
    assert state(direct) == ([], [], [], 0)
    assert post(client, adt("A04", "SYN-10")).json()["status"] == "created"


# --- the move: one managed transaction per message on the shared engine ---------------------


def _engine(disposable_database, monkeypatch, *, statement, lock):
    return verified_engine(
        disposable_database,
        DB_POOL_SIZE="1",
        DB_POOL_MAX_OVERFLOW="0",
        DB_POOL_TIMEOUT_SECONDS="5",
        DB_STATEMENT_TIMEOUT_SECONDS=statement,
        DB_LOCK_TIMEOUT_SECONDS=lock,
    )


@pytest.fixture
def engine(disposable_database, monkeypatch):
    with _engine(disposable_database, monkeypatch, statement="2", lock="1") as test_engine:
        monkeypatch.setattr(db_engine, "_engine", test_engine)
        yield test_engine


def observe(monkeypatch):
    """Records each write block's settings and every statement run on its connection."""
    real_block = hl7_service.write_transaction
    seen = {"blocks": [], "outside": []}

    @contextmanager
    def observed():
        with real_block() as conn:
            settings = [
                conn.exec_driver_sql(f"SHOW {s}").scalar_one()
                for s in ("transaction_read_only", "statement_timeout", "lock_timeout")
            ]
            xid = conn.exec_driver_sql("SELECT pg_current_xact_id()::text").scalar_one()
            seen["blocks"].append((*settings, xid))
            yield conn

    def refuse_legacy_connection():
        seen["outside"].append("get_connection")
        raise AssertionError("HL7 processing opened a legacy connection")

    monkeypatch.setattr(hl7_service, "write_transaction", observed)
    monkeypatch.setattr("database.get_connection", refuse_legacy_connection)
    return seen


def test_each_message_is_processed_in_one_managed_transaction(monkeypatch, engine, client, direct):
    seen = observe(monkeypatch)

    assert post(client, adt("A04", "SYN-11")).json()["status"] == "created"
    assert post(client, adt("A04", "SYN-11")).json()["status"] == "duplicate"
    assert post(client, adt("A04", "SYN-12")).json()["status"] == "already_exists"
    assert post(client, adt("A08", "SYN-13", last="Moved")).json()["status"] == "updated"
    assert post(client, adt("A08", "SYN-14", mrn="SYN-UNKNOWN")).status_code == 400

    assert [block[:3] for block in seen["blocks"]] == [("off", "2s", "1s")] * 5
    assert len({block[3] for block in seen["blocks"]}) == 5  # one transaction each
    assert seen["outside"] == []
    assert engine.pool.checkedout() == 0
    assert [row[2] for row in state(direct)[2]] == ["SYN-11", "SYN-12", "SYN-13"]


def test_a_message_waiting_too_long_for_a_lock_is_an_application_error_and_recovers(
    monkeypatch, disposable_database, engine, client, direct
):
    real = hl7_service.write_transaction
    escaped = []

    @contextmanager
    def recording():
        try:
            with real() as conn:
                yield conn
        except BaseException as exc:
            escaped.append(exc)
            raise

    monkeypatch.setattr(hl7_service, "write_transaction", recording)
    with verified_connection(disposable_database) as holder:
        holder.autocommit = False
        holder.execute("SET idle_in_transaction_session_timeout = '5s'")  # server-side bound
        holder.execute(
            "INSERT INTO hl7_messages "
            "(sending_application, sending_facility, message_control_id, message_type) "
            "VALUES (%s, %s, 'SYN-15', 'ADT^A04')",
            (APP, FACILITY),
        )
        started = time.monotonic()
        response = post(client, adt("A04", "SYN-15"), ack=True)
        waited = time.monotonic() - started
        holder.rollback()

    assert (response.status_code, msa(response)) == (500, f"MSA|AE|SYN-15|{AE_TEXT}")
    failure = escaped.pop()
    assert isinstance(failure, sa_exc.OperationalError)
    assert isinstance(failure.orig, errors.LockNotAvailable)
    assert sqlstate(failure) == "55P03"
    assert 0.8 <= waited < 4
    assert state(direct) == ([], [], [], 0)
    assert engine.pool.checkedout() == 0

    assert post(client, adt("A04", "SYN-15")).json()["status"] == "created"  # recovered


def test_the_processed_message_lookup_is_a_read_only_transaction(monkeypatch, engine, client):
    real = hl7_tracking.read_only_connection
    modes = []

    @contextmanager
    def observed():
        with real() as conn:
            modes.append(conn.exec_driver_sql("SHOW transaction_read_only").scalar_one())
            yield conn

    monkeypatch.setattr(hl7_tracking, "read_only_connection", observed)
    post(client, adt("A04", "SYN-16"))
    metadata = {
        "sending_application": APP,
        "sending_facility": FACILITY,
        "message_control_id": "SYN-16",
        "message_type": "ADT^A04",
    }

    found = hl7_tracking.get_processed_hl7_message(metadata)
    missing = hl7_tracking.get_processed_hl7_message({**metadata, "message_control_id": "NONE"})

    assert found == {"id": found["id"], "message_type": "ADT^A04", "status": "processed"}
    assert isinstance(found["id"], int)
    assert missing is None
    assert modes == ["on", "on"]
    assert engine.pool.checkedout() == 0


# --- contract: only the MRN system identifies the patient ---------------------------------


def test_an_identifier_with_the_same_value_in_another_system_is_never_matched(client, direct):
    other = direct.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Other', 'System', '1970-01-01', 'unknown') RETURNING id"
    ).fetchone()[0]
    direct.execute(
        "INSERT INTO patient_identifiers (patient_id, system, value) "
        "VALUES (%s, 'urn:synthetic:other', 'SYN-M12-001')",
        (other,),
    )

    rejected = post(client, adt("A08", "SYN-17"))
    created = post(client, adt("A04", "SYN-18")).json()

    assert (rejected.status_code, rejected.json()) == (
        400,
        {"detail": "Cannot update patient: MRN not found."},
    )
    assert created["status"] == "created"
    assert created["patient_id"] != other
    patients, identifiers, messages, _ = state(direct)
    assert patients[0] == (other, "Other", "System", "1970-01-01", "unknown")  # untouched
    assert identifiers == [
        (other, "urn:synthetic:other", "SYN-M12-001"),
        (created["patient_id"], MRN_SYSTEM, "SYN-M12-001"),
    ]
    assert [m[2] for m in messages] == ["SYN-18"]


def test_the_processed_message_lookup_reports_only_processed_messages(direct):
    direct.execute(
        "INSERT INTO hl7_messages "
        "(sending_application, sending_facility, message_control_id, message_type, status) "
        "VALUES (%s, %s, 'SYN-19', 'ADT^A04', 'failed'), "
        "(%s, %s, 'SYN-20', 'ADT^A08', 'processed')",
        (APP, FACILITY, APP, FACILITY),
    )
    metadata = {"sending_application": APP, "sending_facility": FACILITY, "message_type": "-"}

    assert (
        hl7_tracking.get_processed_hl7_message({**metadata, "message_control_id": "SYN-19"}) is None
    )
    found = hl7_tracking.get_processed_hl7_message({**metadata, "message_control_id": "SYN-20"})
    assert found == {"id": found["id"], "message_type": "ADT^A08", "status": "processed"}
    other_sender = {**metadata, "sending_facility": "OTHER", "message_control_id": "SYN-20"}
    assert hl7_tracking.get_processed_hl7_message(other_sender) is None
