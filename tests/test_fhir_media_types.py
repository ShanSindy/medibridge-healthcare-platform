"""FHIR response media types (P4-M1).

FHIR JSON resources, searchsets and the CapabilityStatement are served as
application/fhir+json, the same type the Practitioner routes, the FHIR OperationOutcome
errors and the CapabilityStatement's own `format` declaration use. Bodies, status codes and
authorization are unchanged. Patient lookups are patched, so these tests check response
headers and the authorization rules, not database content.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import main
from auth_dependencies import get_current_user

FHIR_JSON = "application/fhir+json"
PATIENT = {
    "id": 7,
    "first_name": "Ann",
    "last_name": "Lee",
    "date_of_birth": date(1990, 1, 1),
    "gender": "female",
}
ADMIN = {
    "id": None,
    "username": "synthetic.fhir.admin",
    "email": "fhir.admin@example.org",
    "role": "admin",
    "is_active": True,
}


@pytest.fixture
def admin_client():
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: ADMIN
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def patients(monkeypatch):
    monkeypatch.setattr(
        "routers.fhir.get_patient_by_id",
        lambda pid: dict(PATIENT) if pid == 7 else None,
    )
    monkeypatch.setattr("routers.fhir.get_patient_identifiers", lambda pid: [])
    monkeypatch.setattr("routers.fhir.search_patients", lambda **kwargs: ([dict(PATIENT)], 1))
    monkeypatch.setattr("routers.fhir.get_identifiers_for_patients", lambda ids: {})


def test_metadata_is_served_as_fhir_json_and_matches_its_declared_format():
    response = TestClient(main.app).get("/fhir/metadata")

    assert response.status_code == 200
    assert response.headers["content-type"] == FHIR_JSON
    assert response.json()["format"] == [FHIR_JSON]


def test_patient_read_is_served_as_fhir_json(admin_client, patients):
    response = admin_client.get("/fhir/Patient/7")

    assert response.status_code == 200
    assert response.headers["content-type"] == FHIR_JSON
    body = response.json()
    assert body["resourceType"] == "Patient"
    assert body["id"] == "7"


def test_patient_searchset_is_served_as_fhir_json(admin_client, patients):
    response = admin_client.get("/fhir/Patient", params={"family": "Lee"})

    assert response.status_code == 200
    assert response.headers["content-type"] == FHIR_JSON
    body = response.json()
    assert body["resourceType"] == "Bundle"
    assert body["type"] == "searchset"
    assert body["total"] == 1


def test_missing_patient_keeps_its_operation_outcome(admin_client, patients):
    response = admin_client.get("/fhir/Patient/999")

    assert response.status_code == 404
    assert response.headers["content-type"] == FHIR_JSON
    assert response.json()["resourceType"] == "OperationOutcome"


def test_openapi_declares_fhir_json_for_the_corrected_routes():
    schema = main.app.openapi()

    for path in ("/fhir/metadata", "/fhir/Patient/{patient_id}", "/fhir/Patient"):
        content = schema["paths"][path]["get"]["responses"]["200"]["content"]
        assert FHIR_JSON in content, path
        assert "application/json" not in content, path


def test_unauthenticated_patient_read_is_still_rejected():
    response = TestClient(main.app).get("/fhir/Patient/7")

    assert response.status_code == 401
