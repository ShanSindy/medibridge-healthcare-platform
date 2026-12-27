"""
A reused HL7 control ID: a resend of the same content is a duplicate, different content is a
conflict that changes nothing and is audited. Also revision 0004, which stores the digest.
Synthetic data only, against disposable databases.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient

import db_schema
import main
import schema_inspection as si
from alembic import command
from auth_dependencies import get_current_user
from hl7_parser import message_digest
from hl7_service import register_patient_from_hl7
from tests import db_safety
from tests.disposable_database import DisposableDatabase
from tests.pg_helpers import verified_connection, verified_engine

ROOT = Path(__file__).resolve().parents[1]


def adt(last="Synthetic", event="A04", sent_at="20311201120000", control_id="SYN-C-1", end="\r"):
    return end.join(
        [
            f"MSH|^~\\&|SYN_APP|SYN_FAC|MEDIBRIDGE|MEDIBRIDGE|{sent_at}||ADT^{event}|"
            f"{control_id}|P|2.5",
            f"PID|1||SYN-200^^^SYN_FAC^MR||{last}^Avery||19840315|F",
        ]
    )


@pytest.fixture
def client(disposable_database):
    with verified_connection(disposable_database) as conn:
        user_id = conn.execute(
            "INSERT INTO users (username, email, password_hash, role) "
            "VALUES ('synthetic.conflict', 'conflict@example.org', 'unused', 'admin') RETURNING id"
        ).fetchone()[0]
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {"id": user_id, "role": "admin"}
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


def query(database, statement):
    with verified_connection(database) as conn:
        return conn.execute(statement).fetchall()


def test_the_digest_ignores_line_endings_and_the_message_time():
    assert message_digest(adt()) == message_digest(adt(sent_at="20311202000000", end="\n"))
    assert message_digest(adt()) != message_digest(adt(last="Different"))
    assert message_digest(adt()) != message_digest(adt(event="A08"))


def test_the_digest_ignores_what_a_rebuilt_resend_may_change():
    def built(recorded, structure="", trailing=""):
        return (
            f"MSH|^~\\&|SYN_APP|SYN_FAC|M|M|{recorded}||ADT^A04{structure}|SYN-C-1|P|2.5\r"
            f"EVN|A04|{recorded}\r"
            f"PID|1||SYN-200^^^SYN_FAC^MR||Synthetic^Avery||19840315|F{trailing}"
        )

    first = message_digest(built("20311201120000"))

    assert message_digest(built("20311202000000", "^ADT_A01", "||")) == first


def test_a_resend_is_a_duplicate(client):
    assert post(client, adt()).json()["status"] == "created"

    response = post(client, adt(sent_at="20311202000000", end="\n"))

    assert (response.status_code, response.json()["status"]) == (200, "duplicate")


@pytest.mark.parametrize("ack", [False, True])
@pytest.mark.parametrize("changed", [{"last": "Different"}, {"event": "A08"}])
def test_different_content_under_a_used_control_id_is_a_conflict(
    client, disposable_database, changed, ack
):
    post(client, adt())

    response = post(client, adt(**changed), ack=ack)

    assert response.status_code == 409
    if ack:
        assert "\rMSA|AR|SYN-C-1|Message control ID was already used" in response.text
    else:
        assert response.json()["detail"].startswith("Message control ID was already used")
    assert "Different" not in response.text
    assert query(disposable_database, "SELECT last_name FROM patients") == [("Synthetic",)]
    assert query(disposable_database, "SELECT COUNT(*) FROM hl7_messages") == [(1,)]
    assert query(
        disposable_database,
        "SELECT a.outcome, a.details->>'source', a.resource_id = m.id::text "
        "FROM audit_logs a, hl7_messages m WHERE a.action = 'hl7.control_id_conflict'",
    ) == [("failure", "hl7", True)]


def test_a_record_without_a_digest_is_still_a_duplicate(client, disposable_database):
    post(client, adt())
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_messages SET payload_sha256 = NULL")

    assert post(client, adt(last="Different")).json()["status"] == "duplicate"


def test_concurrent_messages_sharing_a_control_id_apply_exactly_one(disposable_database):
    messages = [adt(last=f"Synthetic{index}") for index in range(4)]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(register_patient_from_hl7, messages))

    assert sorted(result["status"] for result in results) == ["conflict"] * 3 + ["created"]
    assert query(disposable_database, "SELECT COUNT(*) FROM patients") == [(1,)]


def test_concurrent_identical_messages_are_one_registration_and_duplicates(disposable_database):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(register_patient_from_hl7, [adt()] * 4))

    assert sorted(result["status"] for result in results) == ["created"] + ["duplicate"] * 3


# --- revision 0004 ----------------------------------------------------------------------


@pytest.fixture
def fresh_db(test_database_config):
    database = DisposableDatabase(test_database_config, db_safety.new_database_name())
    try:
        database.create()
        yield database
    finally:
        database.drop()
        assert database.dropped


def upgrade(database, revision):
    config = Config(str(ROOT / "alembic.ini"))
    with verified_engine(database, DB_NAME=database.name) as engine:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            config.attributes["database_name"] = database.name
            command.upgrade(config, revision)
            connection.commit()


def snapshot_of(database, metadata):
    with verified_connection(database) as conn:
        conn.autocommit = False
        try:
            si.materialize_expected(conn, metadata, "schema_expected_0004")
            return si.snapshot(conn, "schema_expected_0004")
        finally:
            conn.rollback()


def classify(database, session_database):
    expected = {
        "expected": snapshot_of(session_database, db_schema.metadata),
        "expected_appointment": snapshot_of(session_database, db_schema.appointment_metadata),
        "expected_head": snapshot_of(session_database, db_schema.head_metadata),
    }
    with verified_connection(database) as conn:
        return si.inspect_migration_state(conn, database_name=database.name, **expected)


def test_a_0003_database_upgrades_keeping_its_messages(fresh_db, disposable_database):
    upgrade(fresh_db, db_schema.APPOINTMENT_REVISION)
    with verified_connection(fresh_db) as conn:
        conn.execute(
            "INSERT INTO hl7_messages (sending_application, sending_facility, "
            "message_control_id, message_type) VALUES ('SYN', 'SYN', 'OLD-1', 'ADT^A04')"
        )
    assert classify(fresh_db, disposable_database).state == si.ALEMBIC_APPOINTMENT_STATE

    upgrade(fresh_db, "head")

    assert query(fresh_db, "SELECT message_control_id, payload_sha256 FROM hl7_messages") == [
        ("OLD-1", None)
    ]
    assert classify(fresh_db, disposable_database) == si.MigrationState(si.ALEMBIC_HEAD_STATE, ())
