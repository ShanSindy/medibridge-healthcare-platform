"""
Characterization of GET /appointments before the schedule parameters were added.

These requests use none of the new parameters, so they must keep their responses: the
same records, keys, key order and ordering, no X-Total-Count header, and the same
validation of the existing filters. They run against this session's disposable database
and passed on the unmodified router before the schedule parameters were added.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

# The HTTP key order follows the response model's field order, as it always has.
FIELDS = [
    "patient_id",
    "provider_id",
    "starts_at",
    "ends_at",
    "reason",
    "id",
    "status",
    "created_at",
    "version",
]

PLUS_TWO = timezone(timedelta(hours=2))
MINUS_SIX = timezone(timedelta(hours=-6))

# (patient, provider, starts_at, ends_at, status, reason). a1 and a3 share a start time,
# so the id breaks the tie; offsets differ; one reason is NULL; every status is present.
SYNTHETIC = {
    "a1": (
        "p1",
        "r1",
        datetime(2031, 5, 1, 10, 0, tzinfo=UTC),
        datetime(2031, 5, 1, 10, 30, tzinfo=UTC),
        "scheduled",
        "Synthetic check-up",
    ),
    "a2": (
        "p2",
        "r1",
        datetime(2031, 5, 1, 9, 0, tzinfo=UTC),
        datetime(2031, 5, 1, 9, 30, tzinfo=UTC),
        "completed",
        None,
    ),
    "a3": (
        "p1",
        "r2",
        datetime(2031, 5, 1, 10, 0, tzinfo=UTC),
        datetime(2031, 5, 1, 11, 0, tzinfo=UTC),
        "cancelled",
        "Synthetic follow-up",
    ),
    "a4": (
        "p2",
        "r2",
        datetime(2031, 5, 2, 8, 0, tzinfo=PLUS_TWO),
        datetime(2031, 5, 2, 9, 0, tzinfo=PLUS_TWO),
        "scheduled",
        "Synthetic review",
    ),
    "a5": (
        "p1",
        "r1",
        datetime(2031, 4, 30, 23, 0, tzinfo=MINUS_SIX),
        datetime(2031, 4, 30, 23, 45, tzinfo=MINUS_SIX),
        "scheduled",
        "Synthetic early visit",
    ),
}
# Pinned order: starts_at, then id. 05:00Z, 09:00Z, 10:00Z (a1), 10:00Z (a3), 06:00Z next day.
BY_START = ["a5", "a2", "a1", "a3", "a4"]


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def seeded(direct):
    ids = {}
    for name, (first, last) in {"p1": ("Rowan", "Ledger"), "p2": ("Ada", "Quill")}.items():
        ids[name] = direct.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, %s, '1980-01-01', 'other') RETURNING id",
            (first, last),
        ).fetchone()[0]
    for name, last in {"r1": "Synthetica", "r2": "Placebo"}.items():
        ids[name] = direct.execute(
            "INSERT INTO providers (first_name, last_name, specialty) "
            "VALUES ('Dana', %s, 'Synthetic Medicine') RETURNING id",
            (last,),
        ).fetchone()[0]
    for name, (patient, provider, starts, ends, status, reason) in SYNTHETIC.items():
        ids[name] = direct.execute(
            "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, status, "
            "reason) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (ids[patient], ids[provider], starts, ends, status, reason),
        ).fetchone()[0]
    return ids


ADMIN = {
    "id": None,
    "username": "synthetic.appointment.admin",
    "email": "appointment.admin@example.org",
    "role": "admin",
    "is_active": True,
}


@pytest.fixture
def client():
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: ADMIN
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


def test_unfiltered_list_keeps_records_keys_and_order(client, seeded):
    response = client.get("/appointments")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == [seeded[name] for name in BY_START]
    assert all(list(item) == FIELDS for item in body)
    assert "X-Total-Count" not in response.headers


def test_unfiltered_list_of_an_empty_table_is_an_empty_array(client):
    response = client.get("/appointments")

    assert response.status_code == 200
    assert response.json() == []
    assert "X-Total-Count" not in response.headers


@pytest.mark.parametrize(
    ("filter_name", "wanted"),
    [
        # patient p1 owns a1, a3, a5; provider r2 owns a3, a4; scheduled are a1, a4, a5.
        ("patient", ["a5", "a1", "a3"]),
        ("provider", ["a3", "a4"]),
        ("status_scheduled", ["a5", "a1", "a4"]),
        ("status_cancelled", ["a3"]),
    ],
)
def test_each_existing_filter_keeps_its_results(client, seeded, filter_name, wanted):
    url = {
        "patient": f"/appointments?patient_id={seeded['p1']}",
        "provider": f"/appointments?provider_id={seeded['r2']}",
        "status_scheduled": "/appointments?status=scheduled",
        "status_cancelled": "/appointments?status=cancelled",
    }[filter_name]

    response = client.get(url)

    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [seeded[name] for name in wanted]
    assert "X-Total-Count" not in response.headers


def test_existing_filters_combine_with_and(client, seeded):
    response = client.get(
        f"/appointments?patient_id={seeded['p1']}&provider_id={seeded['r1']}&status=scheduled"
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [seeded["a5"], seeded["a1"]]


def test_status_filter_is_case_sensitive(client, seeded):
    # The status enum rejects other spellings before any query runs.
    response = client.get("/appointments?status=SCHEDULED")

    assert response.status_code == 422


@pytest.mark.parametrize(
    "query",
    ["patient_id=abc", "provider_id=1.5", "status=unknown"],
)
def test_existing_filter_validation_is_unchanged(client, seeded, query):
    response = client.get(f"/appointments?{query}")

    assert response.status_code == 422
