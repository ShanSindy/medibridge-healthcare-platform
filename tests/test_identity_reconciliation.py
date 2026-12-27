"""The reconciliation API: authorization, history, refusals and concurrency. Synthetic data."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

import identity_service
import main
from auth_dependencies import get_current_user
from db_schema import UNSCOPED_MRN_SYSTEM
from identity_service import ReconciliationRefused
from tests.identity_helpers import NORTH, SOUTH, account, legacy_patient, rows, two_sources

REASON = "Matched against the north registration log (synthetic)."
SYSTEMS = "SELECT patient_id, system FROM patient_identifiers ORDER BY id"
HISTORY = (
    "SELECT identifier_id, patient_id, previous_value, new_value, previous_system, new_system, "
    "actor_user_id, reason "
    "FROM identity_reconciliations ORDER BY id"
)


@pytest.fixture
def admin(disposable_database):
    two_sources()
    return account("admin.one", "admin")


@pytest.fixture
def client_for():
    client = TestClient(main.app)

    def as_user(user):
        main.app.dependency_overrides[get_current_user] = lambda: user
        return client

    yield as_user
    main.app.dependency_overrides.clear()


def reconcile(client, identifier_id, **changes):
    body = {
        "namespace": "north",
        "expected_system": UNSCOPED_MRN_SYSTEM,
        "expected_value": "1001",
        "value": "1001",
        "reason": REASON,
    }
    return client.post(f"/identity/identifiers/{identifier_id}/reconcile", json=body | changes)


def test_an_administrator_reconciles_and_the_history_says_so(
    admin, client_for, disposable_database
):
    patient_id, identifier_id = legacy_patient(disposable_database)
    client = client_for(admin)
    listed = client.get("/identity/unscoped-identifiers", params={"value": "1001"}).json()
    assert [item["identifier_id"] for item in listed["items"]] == [identifier_id]

    response = reconcile(client, identifier_id)

    assert response.status_code == 200
    assert rows(disposable_database, SYSTEMS) == [(patient_id, NORTH)]
    assert rows(disposable_database, HISTORY) == [
        (
            identifier_id,
            patient_id,
            "1001",
            "1001",
            UNSCOPED_MRN_SYSTEM,
            NORTH,
            admin["id"],
            REASON,
        )
    ]
    assert rows(
        disposable_database,
        "SELECT user_id, resource_id FROM audit_logs WHERE action = 'identity.reconcile'",
    ) == [(admin["id"], str(patient_id))]
    history = client.get("/identity/reconciliations").json()["items"]
    assert history[0]["new_system"] == NORTH
    assert client.get("/identity/unscoped-identifiers").json()["items"] == []
    assert [n["code"] for n in client.get("/identity/namespaces").json()["items"]] == [
        "north",
        "south",
    ]


def test_a_wrong_assignment_can_be_corrected_and_both_steps_are_kept(
    admin, client_for, disposable_database
):
    patient_id, identifier_id = legacy_patient(disposable_database)
    client = client_for(admin)
    reconcile(client, identifier_id)

    response = reconcile(client, identifier_id, namespace="south", expected_system=NORTH)

    assert response.status_code == 200
    assert rows(disposable_database, SYSTEMS) == [(patient_id, SOUTH)]
    assert [row[4:6] for row in rows(disposable_database, HISTORY)] == [
        (UNSCOPED_MRN_SYSTEM, NORTH),
        (NORTH, SOUTH),
    ]


def test_a_namespace_that_already_holds_the_value_is_not_merged_into(
    admin, client_for, disposable_database
):
    first, _ = legacy_patient(disposable_database, value="old")
    client = client_for(admin)
    second, identifier_id = legacy_patient(disposable_database, value="1001", given="Other")
    third, other_identifier = legacy_patient(disposable_database, value="2002")
    reconcile(client, identifier_id)

    response = reconcile(client, other_identifier, expected_value="2002")

    assert response.status_code == 409
    assert "nothing was changed" in response.json()["detail"]
    assert rows(disposable_database, SYSTEMS) == [
        (first, UNSCOPED_MRN_SYSTEM),
        (second, NORTH),
        (third, UNSCOPED_MRN_SYSTEM),
    ]
    assert len(rows(disposable_database, HISTORY)) == 1


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"namespace": "nowhere"}, 422),
        ({"expected_system": SOUTH}, 409),
        ({"expected_value": "1002"}, 409),
        ({"reason": "too short"}, 422),
        ({"reason": "          x"}, 422),
        ({"patient_id": 5}, 422),
        ({"value": "   "}, 422),
        ({"value": "a\x00b"}, 422),
        ({"namespace": "no\x00rth"}, 422),
        ({"reason": "a synthetic reason\x00"}, 422),
    ],
)
def test_refused_requests_change_nothing(admin, client_for, disposable_database, changes, status):
    patient_id, identifier_id = legacy_patient(disposable_database)

    response = reconcile(client_for(admin), identifier_id, **changes)

    assert response.status_code == status
    assert rows(disposable_database, SYSTEMS) == [(patient_id, UNSCOPED_MRN_SYSTEM)]
    assert rows(disposable_database, HISTORY) == []


@pytest.mark.parametrize("identifier_id", [999_999, 0, 2**31])
def test_an_unknown_identifier_is_not_found(admin, client_for, identifier_id):
    assert reconcile(client_for(admin), identifier_id).status_code == 404


def test_repeating_a_reconciliation_is_refused(admin, client_for, disposable_database):
    _, identifier_id = legacy_patient(disposable_database)
    client = client_for(admin)
    reconcile(client, identifier_id)

    response = reconcile(client, identifier_id, expected_system=NORTH)

    assert response.status_code == 409


@pytest.mark.parametrize("role", ["clinician", "scheduler", "viewer"])
def test_only_administrators_may_see_or_reconcile(admin, client_for, disposable_database, role):
    _, identifier_id = legacy_patient(disposable_database)
    client = client_for(account(f"{role}.one", role))

    assert reconcile(client, identifier_id).status_code == 403
    for path in ("namespaces", "unscoped-identifiers", "reconciliations"):
        assert client.get(f"/identity/{path}").status_code == 403
    assert rows(disposable_database, HISTORY) == []


def test_two_people_cannot_both_move_one_identifier(admin, disposable_database):
    _, identifier_id = legacy_patient(disposable_database)
    barrier = Barrier(2)

    def move(namespace):
        barrier.wait(timeout=10)
        try:
            identity_service.reconcile_identifier(
                identifier_id,
                namespace=namespace,
                expected_system=UNSCOPED_MRN_SYSTEM,
                expected_value="1001",
                value="1001",
                reason=REASON,
                actor_id=admin["id"],
            )
        except ReconciliationRefused as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(move, ["north", "south"]))

    assert outcomes == [200, 409]
    assert len(rows(disposable_database, HISTORY)) == 1


def test_a_value_can_be_corrected_within_a_namespace_and_both_are_kept(
    admin, client_for, disposable_database
):
    _patient_id, identifier_id = legacy_patient(disposable_database, value="AN99")
    client = client_for(admin)
    reconcile(client, identifier_id, expected_value="AN99", value="AN99")

    seen = {"expected_system": NORTH, "expected_value": "AN99"}
    response = reconcile(client, identifier_id, value="1001", **seen)
    # A second administrator still looking at the old value cannot overwrite the correction.
    stale = reconcile(client, identifier_id, value="2002", **seen)
    assert stale.status_code == 409

    assert response.status_code == 200
    assert rows(disposable_database, "SELECT system, value FROM patient_identifiers") == [
        (NORTH, "1001")
    ]
    assert [row[2:4] for row in rows(disposable_database, HISTORY)] == [
        ("AN99", "AN99"),
        ("AN99", "1001"),
    ]
