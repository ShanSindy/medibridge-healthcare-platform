"""
A patient an earlier release registered may be stored under text no later message carries. While
such identifiers remain, a sender that has not been cleared creates and updates nobody unknown.
Synthetic data only.
"""

import pytest
from fastapi.testclient import TestClient

import identity_service
import main
from auth_dependencies import get_current_user
from hl7_parser import extract_earlier_mrn_forms, parse_hl7_message
from tests.identity_helpers import NORTH, account, legacy_patient, message, rows, two_sources

PATIENTS = "SELECT first_name FROM patients ORDER BY id"
NOTE = "New feed, never sent to MediBridge before (synthetic)."


@pytest.fixture
def north(disposable_database):
    return two_sources()[0]


@pytest.fixture
def send():
    client = TestClient(main.app)

    def post(user, body):
        main.app.dependency_overrides[get_current_user] = lambda: user
        return client.post("/hl7/adt", content=body, headers={"Content-Type": "text/plain"})

    yield post
    main.app.dependency_overrides.clear()


# What an earlier release stored for a PID-3 it read as one text, and the MRN the same source
# sends today in a message that no longer carries that text.
HISTORICAL = [
    ("AN99^^^NORTH^AN~1001^^^NORTH^MR", "AN99"),
    ("AN99~1001^^^NORTH^MR", "AN99~1001"),
    ("1001~2002", "1001~2002"),
    ("A\\T\\1001^^^NORTH^MR", "A\\T\\1001"),
    ("SS-000-00^^^NORTH^SS", "SS-000-00"),
]


@pytest.mark.parametrize(("field_then", "stored"), HISTORICAL)
def test_the_earlier_release_stored_what_the_later_message_does_not_carry(field_then, stored):
    assert field_then.split("^")[0].strip() == stored
    now = parse_hl7_message(message())
    assert stored not in extract_earlier_mrn_forms(now)


@pytest.mark.parametrize("stored", [stored for _, stored in HISTORICAL])
@pytest.mark.parametrize("kind", ["ADT^A04", "ADT^A08"])
def test_an_unknown_mrn_is_held_while_unscoped_identifiers_remain(
    north, send, disposable_database, stored, kind
):
    legacy_patient(disposable_database, value=stored)

    response = send(north, message(kind=kind))

    assert response.status_code == 409
    assert rows(disposable_database, PATIENTS) == [("Legacy",)]
    assert rows(disposable_database, "SELECT count(*) FROM hl7_messages") == [(0,)]


def test_reconciling_the_last_identifier_ends_the_hold(north, send, disposable_database):
    _, identifier_id = legacy_patient(disposable_database, value="AN99")
    assert send(north, message()).status_code == 409

    identity_service.reconcile_identifier(
        identifier_id,
        namespace="north",
        expected_system=identity_service.UNSCOPED_MRN_SYSTEM,
        expected_value="AN99",
        value="1001",
        reason="Confirmed with the north register (synthetic).",
        actor_id=account("admin.one", "admin")["id"],
    )

    assert send(north, message()).json()["status"] == "already_exists"
    assert send(north, message(control_id="C2", mrn="3003")).json()["status"] == "created"


def test_a_cleared_sender_registers_and_others_stay_held(north, send, disposable_database):
    legacy_patient(disposable_database, value="AN99")
    found = rows(disposable_database, "SELECT id FROM users WHERE username = 'south.feed'")
    south_user = {"id": found[0][0], "role": "clinician"}

    identity_service.confirm_legacy_review("north", NOTE)

    assert send(north, message()).json()["status"] == "created"
    held = send(south_user, message(facility="SOUTH", authority="SOUTH"))
    assert held.status_code == 409
    assert rows(
        disposable_database,
        "SELECT count(*) FROM audit_logs WHERE action = 'identity.legacy_review'",
    ) == [(1,)]
    assert rows(disposable_database, "SELECT system, value FROM patient_identifiers ORDER BY id")[
        1
    ] == (NORTH, "1001")


def test_a_cleared_sender_is_still_blocked_by_a_matching_unscoped_value(
    north, send, disposable_database
):
    legacy_patient(disposable_database, value="1001")
    identity_service.confirm_legacy_review("north", NOTE)

    assert send(north, message()).status_code == 409


def test_a_new_installation_holds_nothing(north, send, disposable_database):
    assert send(north, message()).json()["status"] == "created"
    update = send(north, message(kind="ADT^A08", control_id="C2", mrn="9999"))
    assert update.status_code == 400


@pytest.mark.parametrize("note", ["", "too short", "x" * 501, "line\nbreak in the reason"])
def test_clearing_a_sender_needs_a_reason(north, note):
    with pytest.raises(identity_service.ConfigurationRefused):
        identity_service.confirm_legacy_review("north", note)


def test_clearing_an_unknown_namespace_is_refused(north):
    with pytest.raises(identity_service.ConfigurationRefused):
        identity_service.confirm_legacy_review("nowhere", NOTE)


def test_a_second_sender_of_an_uncleared_namespace_is_held_too(north, send, disposable_database):
    legacy_patient(disposable_database, value="AN99")
    lab = account("lab.feed")
    identity_service.add_interface(
        application="NEWLAB",
        facility="NORTH",
        username="lab.feed",
        namespace="north",
        assigning_authority="NORTH",
    )

    assert send(lab, message(application="NEWLAB")).status_code == 409
    assert rows(disposable_database, PATIENTS) == [("Legacy",)]


def test_a_clearance_does_not_cover_identifiers_written_after_it(north, send, disposable_database):
    legacy_patient(disposable_database, value="AN98")
    identity_service.confirm_legacy_review("north", NOTE)
    # As an older release would write it while rolled back.
    legacy_patient(disposable_database, value="AN99", given="Rollback")

    assert send(north, message()).status_code == 409

    identity_service.confirm_legacy_review("north", NOTE)
    assert send(north, message()).json()["status"] == "created"


def test_a_clearance_can_be_withdrawn(north, send, disposable_database):
    legacy_patient(disposable_database, value="AN99")
    identity_service.confirm_legacy_review("north", NOTE)

    identity_service.withdraw_legacy_review("north")

    assert send(north, message()).status_code == 409
    assert rows(
        disposable_database,
        "SELECT action FROM audit_logs WHERE action LIKE 'identity.legacy%%' "
        "OR action = 'hl7.sender_held' ORDER BY id",
    ) == [("identity.legacy_review",), ("identity.legacy_review_withdraw",), ("hl7.sender_held",)]


def test_a_namespace_can_be_declared_already_cleared(north, send, disposable_database):
    legacy_patient(disposable_database, value="AN99")
    identity_service.add_namespace("east", "urn:synthetic:east", NOTE)
    east = account("east.feed")
    identity_service.add_interface(
        application="APP",
        facility="EAST",
        username="east.feed",
        namespace="east",
        assigning_authority="EAST",
    )

    assert send(east, message(facility="EAST", authority="EAST")).json()["status"] == "created"
