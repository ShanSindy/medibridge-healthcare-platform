"""
Authenticated HL7 request limits against real PostgreSQL (P5-M6).

Nothing is patched here: the request carries a real access token (the real get_current_user runs
against the users table), the real HL7 service writes to the disposable database, and committed
state is read through a separate identity-checked connection. The body over the limit is a valid
ADT^A04 with padding, so without the limit it would be registered; the test proves it is not.
Synthetic data only.
"""

import secrets
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

import main
from request_limits import DEFAULT_BODY_LIMIT
from tests import db_safety
from token_service import create_access_token
from user_service import create_user, get_user_by_id


@pytest.fixture
def db(disposable_database):
    opened = []

    def connect():
        conn = psycopg.connect(
            **disposable_database.config.connect_kwargs(disposable_database.name),
            autocommit=True,
        )
        opened.append(conn)
        found, role_oid = db_safety.fetch_identity(conn, disposable_database.name)
        db_safety.check_identity(
            session_name=disposable_database.name,
            created=disposable_database.created,
            found=found,
            current_role_oid=role_oid,
            require_marker=True,
        )
        return conn

    yield connect
    for conn in opened:
        conn.close()


@pytest.fixture
def sender(db):
    """A real active administrator and a real access token for them."""
    db()  # proves the session database before any write
    user = create_user(
        username=f"hl7.limit.{uuid4().hex[:12]}",
        email=f"hl7.limit.{uuid4().hex[:12]}@example.org",
        password=secrets.token_urlsafe(24),
        role="admin",
    )
    current = get_user_by_id(user["id"])
    token = create_access_token(current["id"], current["credentials_version"])
    return {"id": current["id"], "headers": {"Authorization": f"Bearer {token}"}}


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def adt(mrn: str, control_id: str, padding: str = "") -> str:
    return (
        "MSH|^~\\&|REGISTRATION|HOSPITAL|MEDIBRIDGE|HOSPITAL|"
        f"20261209120000||ADT^A04|{control_id}|P|2.5\r"
        "EVN|A04|20261209120000\r"
        f"PID|1||{mrn}^^^HOSPITAL^MR||Limit^Synthetic||19950722|F\r" + padding
    )


def scalar(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def chunks_of(text: str, size: int = 64 * 1024):
    data = text.encode("utf-8")
    for start in range(0, len(data), size):
        yield data[start : start + size]


def test_authenticated_chunked_hl7_over_the_limit_is_413_and_persists_nothing(client, sender, db):
    conn = db()
    mrn = f"MRN-LIM-{uuid4().hex[:10]}"
    control_id = f"LIM-{uuid4().hex[:10]}"
    # A valid registration whose trailing segment pushes the body one byte over the default limit.
    padding = "NTE|1||" + "x" * (DEFAULT_BODY_LIMIT + 1)
    body = adt(mrn, control_id, padding)
    assert len(body.encode("utf-8")) > DEFAULT_BODY_LIMIT

    patients_before = scalar(conn, "SELECT count(*) FROM patients")
    messages_before = scalar(conn, "SELECT count(*) FROM hl7_messages")
    audit_before = scalar(conn, "SELECT count(*) FROM audit_logs")

    response = client.post(
        "/hl7/adt",
        content=chunks_of(body),
        headers={"Content-Type": "text/plain", **sender["headers"]},
    )

    assert response.status_code == 413
    assert scalar(conn, "SELECT count(*) FROM patients") == patients_before
    assert scalar(conn, "SELECT count(*) FROM patient_identifiers WHERE value = %s", (mrn,)) == 0
    assert scalar(conn, "SELECT count(*) FROM hl7_messages") == messages_before
    assert scalar(conn, "SELECT count(*) FROM audit_logs") == audit_before


def test_authenticated_valid_hl7_within_the_limit_persists_exactly_once(client, sender, db):
    conn = db()
    mrn = f"MRN-OK-{uuid4().hex[:10]}"
    control_id = f"OK-{uuid4().hex[:10]}"
    body = adt(mrn, control_id)
    assert len(body.encode("utf-8")) < DEFAULT_BODY_LIMIT

    first = client.post(
        "/hl7/adt",
        content=chunks_of(body),
        headers={"Content-Type": "text/plain", **sender["headers"]},
    )

    assert first.status_code == 200
    assert first.json()["status"] == "created"
    patient_id = first.json()["patient_id"]
    assert scalar(conn, "SELECT count(*) FROM patients WHERE id = %s", (patient_id,)) == 1
    assert scalar(conn, "SELECT count(*) FROM patient_identifiers WHERE value = %s", (mrn,)) == 1
    assert (
        scalar(
            conn, "SELECT count(*) FROM hl7_messages WHERE message_control_id = %s", (control_id,)
        )
        == 1
    )
    assert (
        scalar(
            conn,
            "SELECT count(*) FROM audit_logs WHERE resource_type = 'patient' AND resource_id = %s"
            " AND action = 'patient.create' AND user_id = %s",
            (str(patient_id), sender["id"]),
        )
        == 1
    )

    # The same message again is a duplicate: nothing else is written.
    replay = client.post(
        "/hl7/adt",
        content=chunks_of(body),
        headers={"Content-Type": "text/plain", **sender["headers"]},
    )
    assert replay.status_code == 200
    assert replay.json()["status"] == "duplicate"
    assert scalar(conn, "SELECT count(*) FROM patients WHERE id = %s", (patient_id,)) == 1
    assert (
        scalar(
            conn, "SELECT count(*) FROM hl7_messages WHERE message_control_id = %s", (control_id,)
        )
        == 1
    )


def test_declared_length_over_the_limit_is_413_before_the_service_runs(client, sender, db):
    conn = db()
    mrn = f"MRN-DEC-{uuid4().hex[:10]}"
    body = adt(mrn, f"DEC-{uuid4().hex[:10]}", "NTE|1||" + "x" * DEFAULT_BODY_LIMIT)
    patients_before = scalar(conn, "SELECT count(*) FROM patients")

    response = client.post(
        "/hl7/adt",
        content=body.encode("utf-8"),
        headers={"Content-Type": "text/plain", **sender["headers"]},
    )

    assert response.status_code == 413
    assert scalar(conn, "SELECT count(*) FROM patients") == patients_before
    assert scalar(conn, "SELECT count(*) FROM patient_identifiers WHERE value = %s", (mrn,)) == 0
