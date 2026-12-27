"""Synthetic cross-standard workflow (P4-M3).

HL7 v2.5 ADT intake, FHIR retrieval and integration activity.

One scenario against the disposable database, with synthetic identifiers and names only. It checks
that a registration is acknowledged and retrievable through FHIR, that an update changes the FHIR
representation without changing the patient's identity, that an identical replay is a duplicate with
no effect, that a rejected version creates nothing and is not reported as processed, and that the
administrator activity view lists only processed metadata. The authorization boundaries are checked
for each role. No patient data is taken from existing records.
"""

import pytest
from fastapi.testclient import TestClient

import identity_service
import main
import user_service
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

SENDER, FACILITY = "SYN_DEMO_APP", "SYN_DEMO_CLINIC"
MRN = "SYN-DEMO-0001"
MRN_SECOND = "SYN-DEMO-0002"
FHIR_JSON = "application/fhir+json"
HL7_TEXT = {"Content-Type": "text/plain"}
HL7_ACK = {"Content-Type": "text/plain", "Accept": "application/hl7-v2"}


# The account the synthetic sender is configured for, set by the fixture below.
_ACCOUNTS: dict[str, int] = {}


def user(role):
    return {
        "id": _ACCOUNTS.get(role),
        "username": f"synthetic.{role}",
        "email": f"{role}@example.org",
        "role": role,
        "is_active": True,
    }


def adt(event, control_id, *, mrn=MRN, last="Demo", first="Avery", gender="F", version="2.5"):
    """A synthetic ADT message. Only synthetic names, identifiers and dates."""
    return (
        f"MSH|^~\\&|{SENDER}|{FACILITY}|MEDIBRIDGE|MEDIBRIDGE|20311201120000||ADT^{event}|"
        f"{control_id}|P|{version}\r"
        f"EVN|{event}|20311201120000\r"
        f"PID|1||{mrn}^^^{FACILITY}^MR||{last}^{first}||19840315|{gender}"
    )


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture(autouse=True)
def configured_source(disposable_database):
    """The synthetic sender, configured as an operator would with hl7_sources.py."""
    account = user_service.create_user(
        "synthetic.clinician", "clinician@example.org", "synthetic-password-123", "clinician"
    )
    identity_service.add_namespace("demo", "https://medibridge.example.org/mrn/demo")
    identity_service.add_interface(
        application=SENDER,
        facility=FACILITY,
        username=account["username"],
        namespace="demo",
        assigning_authority=FACILITY,
    )
    _ACCOUNTS["clinician"] = account["id"]
    yield
    _ACCOUNTS.clear()


@pytest.fixture(autouse=True)
def restore_overrides():
    previous = dict(main.app.dependency_overrides)
    yield
    main.app.dependency_overrides.clear()
    main.app.dependency_overrides.update(previous)


def as_role(role):
    main.app.dependency_overrides[get_current_user] = lambda: user(role)
    return TestClient(main.app, raise_server_exceptions=False)


def counts(conn):
    patients = conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    tracked = conn.execute("SELECT COUNT(*) FROM hl7_messages").fetchone()[0]
    return patients, tracked


def test_hl7_registration_to_fhir_update_with_duplicates_and_activity(direct):
    clinician = as_role("clinician")

    # 1. Register a synthetic patient with an HL7 v2.5 ADT A04. The sender receives an AA with its
    # control ID.
    ack = clinician.post("/hl7/adt", content=adt("A04", "DEMO-A04-1"), headers=HL7_ACK)
    assert ack.status_code == 200
    lines = ack.text.strip().split("\r")
    assert lines[0].endswith("|P|2.5")
    assert any(line.startswith("MSA|AA|DEMO-A04-1") for line in lines)

    # 2. Locate the patient through FHIR search by the synthetic family name.
    search = clinician.get("/fhir/Patient", params={"family": "Demo"})
    assert search.status_code == 200
    assert search.headers["content-type"] == FHIR_JSON
    bundle = search.json()
    assert bundle["total"] == 1
    patient_id = bundle["entry"][0]["resource"]["id"]

    # 3. Read the resource and verify the mapped demographics and identifier.
    before = clinician.get(f"/fhir/Patient/{patient_id}")
    assert before.status_code == 200
    assert before.headers["content-type"] == FHIR_JSON
    resource = before.json()
    assert resource["resourceType"] == "Patient"
    assert resource["name"][0]["family"] == "Demo"
    assert resource["name"][0]["given"] == ["Avery"]
    assert resource["birthDate"] == "1984-03-15"
    assert resource["gender"] == "female"
    assert any(identifier["value"] == MRN for identifier in resource["identifier"])

    # 4. Submit an A08 update to the same MRN. The FHIR resource keeps its identifier and changes
    # its content.
    update = clinician.post(
        "/hl7/adt",
        content=adt("A08", "DEMO-A08-1", last="Demo-Smith", gender="M"),
        headers=HL7_TEXT,
    )
    assert update.status_code == 200
    assert update.json()["status"] == "updated"

    after = clinician.get(f"/fhir/Patient/{patient_id}").json()
    assert after["id"] == patient_id
    assert after["name"][0]["family"] == "Demo-Smith"
    assert after["gender"] == "male"
    assert any(identifier["value"] == MRN for identifier in after["identifier"])

    # 5. Replay the identical A08 and A04 messages. Each is a duplicate and changes nothing.
    replay_update = clinician.post(
        "/hl7/adt",
        content=adt("A08", "DEMO-A08-1", last="Demo-Smith", gender="M"),
        headers=HL7_TEXT,
    )
    replay_register = clinician.post("/hl7/adt", content=adt("A04", "DEMO-A04-1"), headers=HL7_TEXT)
    assert replay_update.json()["status"] == "duplicate"
    assert replay_register.json()["status"] == "duplicate"
    assert clinician.get(f"/fhir/Patient/{patient_id}").json() == after
    assert counts(direct) == (1, 2)

    # 6. A message with an unsupported version is rejected: no patient, no tracking row, an AR for
    # the sender.
    rejected = clinician.post(
        "/hl7/adt",
        content=adt("A04", "DEMO-A04-BAD", mrn=MRN_SECOND, version="2.4"),
        headers=HL7_ACK,
    )
    assert rejected.status_code == 400
    assert any(line.startswith("MSA|AR|DEMO-A04-BAD") for line in rejected.text.strip().split("\r"))
    assert counts(direct) == (1, 2)

    # 7. The corrected message with the same control ID is processed normally.
    corrected = clinician.post(
        "/hl7/adt", content=adt("A04", "DEMO-A04-BAD", mrn=MRN_SECOND), headers=HL7_TEXT
    )
    assert corrected.status_code == 200
    assert corrected.json()["status"] == "created"
    assert counts(direct) == (2, 3)

    # 8. The administrator activity view lists the three processed messages, metadata only.
    activity = as_role("admin").get("/hl7/messages", params={"limit": 10})
    assert activity.status_code == 200
    body = activity.json()
    assert set(body) == {"limit", "offset", "items"}
    assert len(body["items"]) == 3
    for item in body["items"]:
        assert set(item) == {
            "id",
            "sending_application",
            "sending_facility",
            "message_type",
            "status",
            "received_at",
        }
        assert item["status"] == "processed"
        assert item["sending_application"] == SENDER
        assert item["sending_facility"] == FACILITY
    assert sorted(item["message_type"] for item in body["items"]) == [
        "ADT^A04",
        "ADT^A04",
        "ADT^A08",
    ]

    # 9. Response minimization: no control IDs, MRNs, names or raw segments appear in the activity
    # view.
    text = activity.text
    for sensitive in (
        "DEMO-A04-1",
        "DEMO-A08-1",
        "DEMO-A04-BAD",
        MRN,
        MRN_SECOND,
        "Demo",
        "MSH|",
        "PID|",
    ):
        assert sensitive not in text


@pytest.mark.parametrize("role", ["clinician", "scheduler", "viewer"])
def test_only_administrators_can_read_integration_activity(role):
    assert as_role(role).get("/hl7/messages").status_code == 403


def test_unauthenticated_activity_request_is_rejected():
    assert TestClient(main.app).get("/hl7/messages").status_code == 401
