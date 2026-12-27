"""
The durable inbound message store: what is recorded for each outcome, that success is never
claimed without a committed change, access, bounds and retention. Synthetic data only.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest
from fastapi.testclient import TestClient

import identity_service
import main
import message_store
import routers.hl7
from auth_dependencies import get_current_user
from tests.identity_helpers import account, legacy_patient, message, rows, two_sources
from tests.pg_helpers import verified_connection

MESSAGES = (
    "SELECT status, error_code, attempt_count, message_control_id "
    "FROM hl7_inbound_messages ORDER BY id"
)
ATTEMPTS = "SELECT outcome, error_code FROM hl7_inbound_attempts ORDER BY id"
NAMES = "SELECT first_name FROM patients ORDER BY id"


@pytest.fixture
def north(disposable_database):
    return two_sources()[0]


@pytest.fixture
def client_for():
    client = TestClient(main.app, raise_server_exceptions=False)

    def as_user(user):
        main.app.dependency_overrides[get_current_user] = lambda: user
        return client

    yield as_user
    main.app.dependency_overrides.clear()


def post(client, body, **headers):
    return client.post("/hl7/adt", content=body, headers={"Content-Type": "text/plain"} | headers)


def test_a_processed_message_and_its_redelivery(north, client_for, disposable_database):
    client = client_for(north)

    assert post(client, message()).json()["status"] == "created"
    assert post(client, message()).json()["status"] == "duplicate"

    assert rows(disposable_database, MESSAGES) == [("processed", "duplicate", 2, "C1")]
    assert rows(disposable_database, ATTEMPTS) == [("processed", None), ("processed", "duplicate")]


def test_an_existing_mrn_is_processed_as_already_exists(north, client_for, disposable_database):
    client = client_for(north)
    post(client, message())

    post(client, message(control_id="C2", given="Other"))

    assert rows(disposable_database, MESSAGES)[1][:2] == ("processed", "already_exists")


@pytest.mark.parametrize(
    ("body", "code", "control_id"),
    [
        ("not an HL7 message", "invalid_message", ""),
        (message().replace("|2.5\r", "|2.4\r"), "unsupported_profile", "C1"),
        (message().replace("19800101", "1980"), "invalid_message", "C1"),
        (message(kind="ADT^A08"), "unknown_patient", "C1"),
        (message(facility="NOWHERE"), "source_not_authorized", "C1"),
        (b"MSH|\xff", "invalid_encoding", ""),
    ],
)
def test_a_refused_message_is_recorded_without_its_content(
    north, client_for, disposable_database, body, code, control_id
):
    response = post(client_for(north), body)

    assert response.status_code in (400, 403)
    assert rows(disposable_database, MESSAGES) == [("rejected", code, 1, control_id)]
    assert rows(disposable_database, NAMES) == []
    stored = rows(disposable_database, "SELECT m::text FROM hl7_inbound_messages m")[0][0]
    assert "Fixture" not in stored
    assert "1001" not in stored.split(",")


def test_a_rejected_update_is_processed_once_the_patient_exists(
    north, client_for, disposable_database
):
    client = client_for(north)
    update = message(control_id="U1", kind="ADT^A08", given="Bea")
    assert post(client, update).status_code == 400
    post(client, message())

    assert post(client, update).json()["status"] == "updated"

    assert rows(disposable_database, MESSAGES)[0] == ("processed", None, 2, "U1")


def test_identity_reconciliation_and_reused_control_ids_are_quarantined(
    north, client_for, disposable_database
):
    client = client_for(north)
    post(client, message(mrn="7"))
    legacy_patient(disposable_database)

    assert post(client, message(control_id="C2")).status_code == 409
    assert post(client, message(mrn="7", given="Changed")).status_code == 409

    assert [row[:2] for row in rows(disposable_database, MESSAGES)] == [
        ("processed", None),
        ("quarantined", "reconciliation_required"),
        ("quarantined", "control_id_conflict"),
    ]


@pytest.mark.parametrize("kind", ["ADT^A04", "ADT^A08"])
def test_a_held_message_is_quarantined_and_processed_after_clearance(
    north, client_for, disposable_database, kind
):
    client = client_for(north)
    legacy_patient(disposable_database, value="AN99")

    assert post(client, message(kind=kind)).status_code == 409
    assert rows(disposable_database, MESSAGES) == [
        ("quarantined", "reconciliation_required", 1, "C1")
    ]

    identity_service.confirm_legacy_review("north", "None of them is north's (synthetic).")
    post(client, message(kind=kind))

    expected = ("processed", None) if kind == "ADT^A04" else ("rejected", "unknown_patient")
    assert rows(disposable_database, MESSAGES)[0][:2] == expected


def test_processed_is_final(north, client_for, disposable_database):
    client = client_for(north)
    post(client, message())
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_interfaces SET is_active = FALSE")

    assert post(client, message()).status_code == 403

    assert rows(disposable_database, MESSAGES) == [("processed", None, 2, "C1")]
    assert rows(disposable_database, ATTEMPTS)[-1] == ("rejected", "source_not_authorized")


def test_the_patient_change_and_processed_status_commit_together(
    north, client_for, disposable_database, monkeypatch
):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic failure after the insert")

    real_mark = message_store.mark
    monkeypatch.setattr(
        message_store,
        "mark",
        lambda conn, message_id, status, code=None: (
            fail() if status == "processed" else real_mark(conn, message_id, status, code)
        ),
    )

    response = post(client_for(north), message(), Accept="application/hl7-v2")

    assert response.status_code == 500
    assert "MSA|AE|C1" in response.text
    assert rows(disposable_database, NAMES) == []
    assert rows(disposable_database, "SELECT count(*) FROM hl7_messages") == [(0,)]
    assert rows(disposable_database, MESSAGES) == [("failed", "processing_error", 1, "C1")]


def test_nothing_is_applied_or_acknowledged_when_receipt_cannot_be_recorded(
    north, client_for, disposable_database, monkeypatch
):
    def unavailable(*args):
        raise psycopg.OperationalError("synthetic outage")

    monkeypatch.setattr(message_store, "receive", unavailable)

    response = post(client_for(north), message(), Accept="application/hl7-v2")

    assert response.status_code == 503
    assert "MSA|AE|C1|Service temporarily unavailable" in response.text
    assert rows(disposable_database, NAMES) == []


def test_interrupted_processing_stays_received_and_a_resend_completes_it(
    north, client_for, disposable_database, monkeypatch
):
    client = client_for(north)

    class Interrupted(BaseException):
        pass

    def interrupt(*args, **kwargs):
        raise Interrupted

    with monkeypatch.context() as patched:
        patched.setattr(routers.hl7, "register_patient_from_hl7", interrupt)
        # The request ends without the handler recording an outcome, as when the process dies.
        assert post(client, message()).status_code == 500
    assert rows(disposable_database, MESSAGES) == [("received", None, 1, "C1")]

    assert post(client, message()).json()["status"] == "created"

    assert rows(disposable_database, MESSAGES) == [("processed", None, 2, "C1")]


def test_an_interrupted_redelivery_shows_as_received(
    north, client_for, disposable_database, monkeypatch
):
    client = client_for(north)
    update = message(kind="ADT^A08")
    post(client, update)

    class Interrupted(BaseException):
        pass

    def interrupt(*args, **kwargs):
        raise Interrupted

    monkeypatch.setattr(routers.hl7, "update_patient_from_hl7", interrupt)
    post(client, update)

    assert rows(disposable_database, MESSAGES) == [("received", None, 2, "C1")]
    assert rows(disposable_database, ATTEMPTS) == [("rejected", "unknown_patient")]


def test_the_cap_drops_the_record_refused_longest_ago(
    north, client_for, disposable_database, monkeypatch
):
    monkeypatch.setattr(message_store, "MAX_REJECTED_PER_ACCOUNT", 2)
    client = client_for(north)

    for control_id in ("A", "B", "A", "C"):
        post(client, message(control_id=control_id).replace("19800101", "x"))

    assert [row[3] for row in rows(disposable_database, MESSAGES)] == ["A", "C"]


def test_a_record_removed_during_processing_does_not_fail_the_message(
    north, client_for, disposable_database, monkeypatch
):
    real = message_store.receive

    def receive_then_lose(*args):
        message_id = real(*args)
        with verified_connection(disposable_database) as conn:
            conn.execute("DELETE FROM hl7_inbound_messages")
        return message_id

    monkeypatch.setattr(message_store, "receive", receive_then_lose)

    assert post(client_for(north), message()).json()["status"] == "created"
    assert rows(disposable_database, MESSAGES) == []


def test_purge_leaves_unresolved_records_unless_asked(
    north, client_for, disposable_database, monkeypatch
):
    monkeypatch.setattr(message_store, "PURGE_BATCH", 1)
    client = client_for(north)
    post(client, message())
    post(client, message(given="Reused"))
    post(client, message(control_id="C2").replace("19800101", "x"))
    with verified_connection(disposable_database) as conn:
        conn.execute("UPDATE hl7_inbound_messages SET last_received_at = now() - interval '9 days'")

    assert message_store.purge(7) == 2
    assert [row[0] for row in rows(disposable_database, MESSAGES)] == ["quarantined"]
    assert message_store.purge(7, include_unresolved=True) == 1


def test_an_unrecordable_rejection_is_still_answered(north, client_for, monkeypatch, caplog):
    def unavailable(*args):
        raise psycopg.OperationalError("secret detail")

    monkeypatch.setattr(message_store, "mark", unavailable)

    response = post(client_for(north), message().replace("19800101", "x"))

    assert response.status_code == 400
    assert "secret detail" not in caplog.text


def test_concurrent_redeliveries_share_one_record(north, disposable_database):
    body = message()
    barrier = Barrier(5)

    def deliver(_):
        barrier.wait(timeout=10)
        return message_store.receive(north["id"], body, body.encode())

    with ThreadPoolExecutor(5) as pool:
        ids = set(pool.map(deliver, range(5)))

    assert len(ids) == 1
    assert rows(disposable_database, MESSAGES) == [("received", None, 5, "C1")]


def test_the_store_is_bounded(north, client_for, disposable_database, monkeypatch):
    monkeypatch.setattr(message_store, "MAX_REJECTED_PER_ACCOUNT", 3)
    monkeypatch.setattr(message_store, "MAX_ATTEMPT_ROWS", 2)
    client = client_for(north)

    for number in range(6):
        post(client, f"invalid {number}")
    for _ in range(4):
        post(client, message())

    assert rows(
        disposable_database,
        "SELECT status, count(*) FROM hl7_inbound_messages GROUP BY status ORDER BY status",
    ) == [("processed", 1), ("rejected", 3)]
    assert rows(
        disposable_database,
        "SELECT m.attempt_count, count(a.id) FROM hl7_inbound_messages m "
        "JOIN hl7_inbound_attempts a ON a.message_id = m.id "
        "WHERE m.status = 'processed' GROUP BY m.id",
    ) == [(4, 2)]


def test_administrators_list_metadata_and_open_one_record(north, client_for, disposable_database):
    post(client_for(north), message())
    post(client_for(north), "invalid")
    client = client_for(account("admin.one", "admin"))

    listing = client.get("/hl7/inbound", params={"status": "processed"}).json()

    (item,) = listing["items"]
    assert "message_control_id" not in item
    assert "payload_sha256" not in item
    assert item["interface_id"] is not None
    detail = client.get(f"/hl7/inbound/{item['id']}").json()
    assert detail["message_control_id"] == "C1"
    assert [attempt["outcome"] for attempt in detail["attempts"]] == ["processed"]
    assert len(client.get("/hl7/inbound").json()["items"]) == 2
    assert client.get("/hl7/inbound/999999").status_code == 404
    assert client.get("/hl7/inbound/0").status_code == 404
    assert client.get("/hl7/inbound", params={"status": "nonsense"}).status_code == 422


@pytest.mark.parametrize("role", ["clinician", "scheduler", "viewer"])
def test_other_roles_cannot_read_the_store(north, client_for, role):
    client = client_for(account(f"{role}.one", role))

    assert client.get("/hl7/inbound").status_code == 403
    assert client.get("/hl7/inbound/1").status_code == 403


def test_purging_old_records_keeps_duplicate_detection(north, client_for, disposable_database):
    client = client_for(north)
    post(client, message())
    with verified_connection(disposable_database) as conn:
        conn.execute(
            "UPDATE hl7_inbound_messages SET last_received_at = now() - interval '10 days'"
        )

    assert message_store.purge(30) == 0
    assert message_store.purge(7) == 1

    assert rows(disposable_database, "SELECT count(*) FROM hl7_inbound_attempts") == [(0,)]
    assert post(client, message()).json()["status"] == "duplicate"


def test_purge_keeps_at_least_a_day(disposable_database):
    with pytest.raises(ValueError, match="one day"):
        message_store.purge(0)
    with pytest.raises(ValueError, match="at most"):
        message_store.purge(1_000_000)
