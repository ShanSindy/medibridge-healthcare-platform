"""HL7 v2 version policy (P4-M2): MSH-12 must be exactly 2.5.

Validation runs in the parser before any patient write or processed-message tracking, so a rejected
message leaves no patient, no tracking row and no consumed duplicate key. The rejection ACK is AR,
correlated by the message control ID, and declares the fixed ACK version 2.5. Synthetic data only,
against this session's disposable database.
"""

import secrets
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import hl7_service
import main
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection
from user_service import create_user

APP, FACILITY = "SYN_V25", "SYN_FAC"
VERSION_DETAIL = "Unsupported or missing HL7 version. Expected 2.5."


def adt(event, control_id, version="2.5", mrn="SYN-V25-001"):
    """A synthetic ADT message. version=None omits MSH-12 entirely."""
    msh = (
        f"MSH|^~\\&|{APP}|{FACILITY}|MEDIBRIDGE|MEDIBRIDGE|20311201120000||ADT^{event}|"
        f"{control_id}|P"
    )
    if version is not None:
        msh += f"|{version}"
    return (
        f"{msh}\r"
        f"EVN|{event}|20311201120000\r"
        f"PID|1||{mrn}^^^{FACILITY}^MR||Synthetic^Avery||19840315|F"
    )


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


def counts(conn):
    patients = conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    tracked = conn.execute("SELECT COUNT(*) FROM hl7_messages").fetchone()[0]
    return patients, tracked


def post(client, message, ack=False):
    accept = "application/hl7-v2" if ack else "application/json"
    return client.post(
        "/hl7/adt", content=message, headers={"Content-Type": "text/plain", "Accept": accept}
    )


def test_valid_a04_is_accepted_with_correlated_aa_and_ack_version_25(client, direct):
    response = post(client, adt("A04", "CTRL-V25-A04-1"), ack=True)

    assert response.status_code == 200
    lines = response.text.strip().split("\r")
    assert lines[0].endswith("|P|2.5")
    assert "MSA|AA|CTRL-V25-A04-1" in lines
    assert counts(direct) == (1, 1)


def test_valid_a08_after_registration_is_accepted(client, direct):
    assert post(client, adt("A04", "CTRL-V25-REG-1")).json()["status"] == "created"

    response = post(client, adt("A08", "CTRL-V25-UPD-1"))

    assert response.status_code == 200
    assert response.json()["status"] == "updated"


@pytest.mark.parametrize(
    "version",
    [
        None,  # MSH-12 missing
        "",  # MSH-12 empty
        " 2.5",  # leading whitespace is not normalized
        "2.5.1",  # later version, not separately authorized
        "2.4",  # earlier version
        "2.3",
        "2.50",
        "x.y",  # malformed
        "2.5~2.3",  # repeated version
    ],
)
def test_invalid_version_is_rejected_without_any_database_effect(client, direct, version):
    response = post(client, adt("A04", "CTRL-V25-BAD-1", version=version))

    assert response.status_code == 400
    assert response.json()["detail"] == VERSION_DETAIL
    assert "Synthetic" not in response.text  # no patient data in the rejection
    assert counts(direct) == (0, 0)


def test_trailing_whitespace_on_msh_is_removed_by_existing_segment_handling(client, direct):
    # Each segment is stripped before its fields are read, as for every field in the parser, so
    # MSH-12 "2.5 " at the end of the MSH line is 2.5. Leading whitespace is still rejected.
    response = post(client, adt("A04", "CTRL-V25-WS-1", version="2.5 "))

    assert response.status_code == 200


def test_version_rejection_gets_ar_with_control_id_and_fixed_ack_version(client, direct):
    response = post(client, adt("A04", "CTRL-V25-AR-1", version="2.4"), ack=True)

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/hl7-v2")
    lines = response.text.strip().split("\r")
    assert lines[0].endswith("|P|2.5")
    assert any(line.startswith("MSA|AR|CTRL-V25-AR-1|") for line in lines)
    assert "2.4" not in response.text  # the sender's version is never echoed
    assert counts(direct) == (0, 0)


def test_rejected_message_does_not_consume_its_control_id(client, direct):
    assert post(client, adt("A04", "CTRL-V25-RETRY-1", version="2.4")).status_code == 400

    retry = post(client, adt("A04", "CTRL-V25-RETRY-1"))

    assert retry.status_code == 200
    assert retry.json()["status"] == "created"
    assert counts(direct) == (1, 1)


def test_invalid_version_with_a_processed_control_id_is_rejected_not_duplicated(client, direct):
    assert post(client, adt("A04", "CTRL-V25-DUP-1")).json()["status"] == "created"

    response = post(client, adt("A04", "CTRL-V25-DUP-1", version="2.3"))

    assert response.status_code == 400
    assert response.json()["detail"] == VERSION_DETAIL
    assert counts(direct) == (1, 1)  # the earlier valid message is unchanged


def test_valid_replay_still_reports_duplicate(client, direct):
    first = post(client, adt("A04", "CTRL-V25-REPLAY-1"))
    replay = post(client, adt("A04", "CTRL-V25-REPLAY-1"))

    assert first.json()["status"] == "created"
    assert replay.status_code == 200
    assert replay.json()["status"] == "duplicate"
    assert counts(direct) == (1, 1)


def test_direct_service_call_is_also_rejected_before_any_write(direct):
    with pytest.raises(ValueError, match="Unsupported or missing HL7 version"):
        hl7_service.register_patient_from_hl7(adt("A04", "CTRL-V25-SVC-1", version="2.4"))

    assert counts(direct) == (0, 0)
