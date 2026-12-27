"""
Source-scoped patient identity over HL7: namespaces, trusted senders, unscoped identifiers
and concurrency, with real interface configuration. Synthetic data only.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import sleep

import psycopg
import pytest
from fastapi.testclient import TestClient

import db_schema
import hl7_service
import identity_service
import main
from auth_dependencies import get_current_user
from hl7_service import register_patient_from_hl7
from identity_service import SourceNotAuthorized
from tests.identity_helpers import (
    NORTH,
    SOUTH,
    account,
    legacy_patient,
    message,
    rows,
    two_sources,
)
from tests.pg_helpers import verified_connection

PATIENTS = (
    "SELECT i.system, i.value, p.first_name FROM patient_identifiers i "
    "JOIN patients p ON p.id = i.patient_id ORDER BY i.system, i.value"
)
TRACKED = "SELECT count(*) FROM hl7_messages"
REFUSALS = "SELECT action, outcome FROM audit_logs WHERE action LIKE 'hl7.%%' ORDER BY id"


@pytest.fixture
def sources(disposable_database):
    return two_sources()


@pytest.fixture
def send():
    client = TestClient(main.app)

    def post(user, body, ack=False):
        main.app.dependency_overrides[get_current_user] = lambda: user
        headers = {"Content-Type": "text/plain"}
        if ack:
            headers["Accept"] = "application/hl7-v2"
        return client.post("/hl7/adt", content=body, headers=headers)

    yield post
    main.app.dependency_overrides.clear()


def test_the_unscoped_system_is_stated_the_same_everywhere():
    assert identity_service.UNSCOPED_MRN_SYSTEM == db_schema.UNSCOPED_MRN_SYSTEM


def south(**changes):
    return message(**({"facility": "SOUTH", "authority": "SOUTH"} | changes))


def test_the_same_mrn_from_two_sources_is_two_patients(sources, send, disposable_database):
    north_user, south_user = sources

    assert send(north_user, message(given="Ada")).json()["status"] == "created"
    assert send(south_user, south(given="Ben")).json()["status"] == "created"
    send(south_user, south(control_id="C2", kind="ADT^A08", given="Bea"))

    assert rows(disposable_database, PATIENTS) == [(NORTH, "1001", "Ada"), (SOUTH, "1001", "Bea")]


def test_an_update_for_an_mrn_only_another_source_holds_finds_nobody(
    sources, send, disposable_database
):
    north_user, south_user = sources
    send(north_user, message(given="Ada"))

    response = send(south_user, south(kind="ADT^A08", given="Ben"))

    assert response.status_code == 400
    assert rows(disposable_database, PATIENTS) == [(NORTH, "1001", "Ada")]


def test_two_interfaces_of_one_namespace_reach_the_same_patient(sources, send, disposable_database):
    north_user, _ = sources
    identity_service.add_interface(
        application="LAB",
        facility="NORTH",
        username="north.feed",
        namespace="north",
        assigning_authority="NORTH",
    )
    send(north_user, message(given="Ada"))

    response = send(north_user, message(application="LAB", control_id="C2", kind="ADT^A08"))

    assert response.json()["status"] == "updated"
    assert rows(disposable_database, PATIENTS) == [(NORTH, "1001", "Avery")]


@pytest.mark.parametrize(
    "body",
    [
        message(facility="NOWHERE"),  # unknown sender
        message(facility="SOUTH", authority="SOUTH"),  # another account's sender
        message(authority="SOUTH"),  # own sender, another source's authority
        message(authority=""),  # no authority where one is required
        message(application="app"),  # the match is exact
    ],
)
def test_a_sender_cannot_speak_for_another_source(sources, send, disposable_database, body):
    north_user, _ = sources

    response = send(north_user, body, ack=True)

    assert response.status_code == 403
    assert "\rMSA|AR|C1|" in response.text
    assert rows(disposable_database, PATIENTS) == []
    assert rows(disposable_database, TRACKED) == [(0,)]
    assert rows(disposable_database, REFUSALS) == [("hl7.source_refused", "failure")]


def test_an_unknown_and_another_accounts_sender_are_refused_alike(sources, send):
    north_user, _ = sources

    unknown = send(north_user, message(facility="NOWHERE"))
    other = send(north_user, south())

    assert unknown.json() == other.json()


def test_a_call_without_an_account_is_refused(sources):
    with pytest.raises(SourceNotAuthorized):
        register_patient_from_hl7(message())


def test_a_missing_authority_is_accepted_only_where_configured(send, disposable_database):
    user = account("plain.feed")
    identity_service.add_namespace("north", NORTH)
    identity_service.add_interface(
        application="APP",
        facility="NORTH",
        username="plain.feed",
        namespace="north",
        allow_missing_authority=True,
    )

    assert send(user, message(authority="")).json()["status"] == "created"
    # It may still not claim one nobody configured for it.
    assert send(user, message(control_id="C2", mrn="2")).status_code == 403


def test_a_message_naming_two_authorities_is_refused(sources, send):
    north_user, _ = sources
    body = message().replace("1001^^^NORTH^MR", "1001^^^NORTH^MR~1001^^^SOUTH^MR")

    response = send(north_user, body)

    assert response.status_code == 400
    assert "more than one assigning authority" in response.json()["detail"]


def test_deactivating_an_interface_stops_it_and_activating_restores_it(
    sources, send, disposable_database
):
    north_user, _ = sources
    identity_service.set_interface_active("APP", "NORTH", False)
    assert send(north_user, message()).status_code == 403

    identity_service.set_interface_active("APP", "NORTH", True)

    assert send(north_user, message()).json()["status"] == "created"


@pytest.mark.parametrize("kind", ["ADT^A04", "ADT^A08"])
def test_an_unscoped_identifier_needs_reconciliation(sources, send, disposable_database, kind):
    north_user, _ = sources
    patient_id, _ = legacy_patient(disposable_database)

    response = send(north_user, message(kind=kind), ack=True)

    assert response.status_code == 409
    assert "\rMSA|AE|C1|Patient identity requires reconciliation" in response.text
    assert rows(disposable_database, "SELECT first_name FROM patients") == [("Legacy",)]
    assert rows(disposable_database, TRACKED) == [(0,)]
    events = "SELECT action, resource_id, outcome FROM audit_logs WHERE action LIKE 'hl7.%%'"
    assert rows(disposable_database, events) == [
        ("hl7.reconciliation_required", str(patient_id), "failure")
    ]


def test_the_same_message_applies_once_the_identifier_is_reconciled(
    sources, send, disposable_database
):
    north_user, south_user = sources
    patient_id, identifier_id = legacy_patient(disposable_database)
    update = message(kind="ADT^A08", given="Ada")
    assert send(north_user, update).status_code == 409

    admin = account("admin.one", "admin")
    identity_service.reconcile_identifier(
        identifier_id,
        namespace="north",
        expected_system="https://medibridge.example.org/mrn",
        expected_value="1001",
        value="1001",
        reason="Registered by the north feed (synthetic).",
        actor_id=admin["id"],
    )

    assert send(north_user, update).json() == {
        "status": "updated",
        "patient_id": patient_id,
        "mrn": "1001",
    }
    # South's own 1001 is now unambiguous, and is somebody else.
    assert send(south_user, south()).json()["status"] == "created"


def test_concurrent_registrations_create_one_patient_per_namespace(sources, disposable_database):
    north_user, south_user = sources
    bodies = [(north_user["id"], message(control_id=f"N{n}")) for n in range(4)]
    bodies += [(south_user["id"], south(control_id=f"S{n}")) for n in range(4)]
    barrier = Barrier(len(bodies))

    def register(item):
        actor_id, body = item
        barrier.wait(timeout=10)
        return register_patient_from_hl7(body, actor_id=actor_id)["status"]

    with ThreadPoolExecutor(len(bodies)) as pool:
        statuses = sorted(pool.map(register, bodies))

    assert statuses == ["already_exists"] * 6 + ["created"] * 2
    assert [row[:2] for row in rows(disposable_database, PATIENTS)] == [
        (NORTH, "1001"),
        (SOUTH, "1001"),
    ]


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "INSERT INTO identifier_namespaces (code, system) "
            "VALUES ('x', 'https://medibridge.example.org/mrn')",
            "identifier_namespaces_system_scoped",
        ),
        (
            "INSERT INTO identifier_namespaces (code, system) "
            "VALUES ('x', 'https://medibridge.example.org/mrn/north')",
            "uq_identifier_namespaces_system",
        ),
        (
            "INSERT INTO hl7_interfaces (sending_application, sending_facility, user_id, "
            "namespace_id) SELECT 'Z', 'Z', user_id, namespace_id FROM hl7_interfaces LIMIT 1",
            "hl7_interfaces_authority_rule",
        ),
        (
            "INSERT INTO hl7_interfaces (sending_application, sending_facility, user_id, "
            "namespace_id, assigning_authority) SELECT sending_application, sending_facility, "
            "user_id, namespace_id, 'Z' FROM hl7_interfaces LIMIT 1",
            "uq_hl7_interfaces_sender",
        ),
    ],
)
def test_the_database_enforces_the_configuration_rules(
    sources, disposable_database, statement, constraint
):
    with (
        verified_connection(disposable_database) as conn,
        pytest.raises(psycopg.errors.IntegrityError) as raised,
    ):
        conn.execute(statement)

    assert raised.value.diag.constraint_name == constraint


@pytest.mark.parametrize("kind", ["ADT^A04", "ADT^A08"])
def test_an_unscoped_identifier_blocks_even_beside_a_scoped_one(
    sources, send, disposable_database, kind
):
    north_user, _ = sources
    send(north_user, message(given="Ada"))
    legacy_patient(disposable_database)  # as the previous release would add after a rollback

    response = send(north_user, message(kind=kind, control_id="C2", given="Bea"))

    assert response.status_code == 409
    assert sorted(rows(disposable_database, "SELECT first_name FROM patients")) == [
        ("Ada",),
        ("Legacy",),
    ]


@pytest.mark.parametrize(
    ("stored", "identifiers", "issued"),
    [
        ("AN99", "AN99^^^NORTH^AN~1001^^^NORTH^MR", "1001"),
        ("A\\T\\B", "A\\T\\B^^^NORTH^MR", "A&B"),
    ],
)
def test_an_identifier_stored_in_an_earlier_form_needs_reconciliation(
    sources, send, disposable_database, stored, identifiers, issued
):
    north_user, _ = sources
    legacy_patient(disposable_database, value=stored)
    body = message().replace("1001^^^NORTH^MR", identifiers)

    response = send(north_user, body)

    assert response.status_code == 409
    assert rows(disposable_database, "SELECT count(*) FROM patients") == [(1,)]

    # The administrator enters the MRN as the source issues it; the resend then finds the
    # patient under it and creates nobody.
    identifier_id = identity_service.list_unscoped_identifiers(1, 0)[0]["identifier_id"]
    identity_service.reconcile_identifier(
        identifier_id,
        namespace="north",
        expected_system=identity_service.UNSCOPED_MRN_SYSTEM,
        expected_value=stored,
        value=issued,
        reason="Corrected from the north registration log (synthetic).",
        actor_id=account("admin.one", "admin")["id"],
    )

    assert send(north_user, body).json()["status"] == "already_exists"
    assert rows(disposable_database, "SELECT count(*) FROM patients") == [(1,)]


def test_deleting_a_patient_during_an_update_does_not_deadlock(
    sources, send, disposable_database, monkeypatch
):
    north_user, _ = sources
    patient_id = send(north_user, message()).json()["patient_id"]
    real_lookup = hl7_service.patient_id_for_mrn
    deletions = []

    def delete_patient(target):  # patient first, then its identifiers, as the REST delete does
        with verified_connection(disposable_database) as conn:
            return conn.execute("DELETE FROM patients WHERE id = %s", (target,)).rowcount

    with ThreadPoolExecutor(1) as pool:

        def lookup_then_delete(conn, *args, lock=True):
            found = real_lookup(conn, *args, lock=lock)
            if lock:  # the patient row is locked now: the delete has to wait for the update
                deletions.append(pool.submit(delete_patient, patient_id))
                sleep(0.5)
            return found

        monkeypatch.setattr(hl7_service, "patient_id_for_mrn", lookup_then_delete)
        response = send(north_user, message(control_id="C2", kind="ADT^A08", given="Bea"))
        assert response.json()["status"] == "updated"
        assert deletions[0].result(timeout=10) == 1

    assert rows(disposable_database, "SELECT count(*) FROM patients") == [(0,)]
