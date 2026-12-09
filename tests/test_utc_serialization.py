"""
Instants in API responses are UTC (Phase 6.5).

PostgreSQL returns a timestamptz in the connection's session time zone, so the same stored
instant used to be written with the offset of whatever zone the database ran in (for
example -06:00 or -05:00 in America/Chicago, depending on the date). Responses now state
every instant in UTC with a trailing "Z". The instant itself never changes; request inputs
that carry any UTC offset are still accepted and compared as instants; the database session
time zone is not touched.

These tests make the database sessions run in America/Chicago (through libpq's PGTZ for the
test engine only) so a response that merely passed the database's text through would fail.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import db_engine
import main
from appointment_service import get_appointment_by_id
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection, verified_engine

CHICAGO_SPRING = datetime(2031, 3, 9, 7, 30, tzinfo=UTC)  # 01:30 CST, 30 min before the change
CHICAGO_FALL = datetime(2031, 11, 2, 6, 30, tzinfo=UTC)  # 01:30 CDT, the first 01:30 that night
CDT = timezone(timedelta(hours=-5))


@pytest.fixture
def chicago_engine(disposable_database, monkeypatch):
    """The process engine, replaced by one whose sessions run in America/Chicago."""
    monkeypatch.setenv("PGTZ", "America/Chicago")
    with verified_engine(disposable_database) as engine:
        monkeypatch.setattr(db_engine, "_engine", engine)
        yield engine


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def client(chicago_engine):
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": None,
        "username": "synthetic.utc.admin",
        "email": "utc.admin@example.org",
        "role": "admin",
        "is_active": True,
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def people(direct):
    patient = direct.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Ada', 'Utc', '1990-01-01', 'unknown') RETURNING id"
    ).fetchone()[0]
    provider = direct.execute(
        "INSERT INTO providers (first_name, last_name, specialty) "
        "VALUES ('Cy', 'Utc', 'Testing') RETURNING id"
    ).fetchone()[0]
    return {"patient": patient, "provider": provider}


def book(client, people, starts_at, minutes=30):
    ends_at = starts_at + timedelta(minutes=minutes)
    return client.post(
        "/appointments",
        json={
            "patient_id": people["patient"],
            "provider_id": people["provider"],
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "reason": "Synthetic",
        },
    )


def instant(text):
    return datetime.fromisoformat(text)


def test_the_test_database_session_really_is_not_utc(chicago_engine, people, client):
    created = book(client, people, CHICAGO_SPRING)
    assert created.status_code == 201

    row = get_appointment_by_id(created.json()["id"])

    assert row["starts_at"].utcoffset() == timedelta(hours=-6)  # the premise of these tests
    assert row["starts_at"] == CHICAGO_SPRING


@pytest.mark.parametrize("moment", [CHICAGO_SPRING, CHICAGO_FALL], ids=["spring", "fall"])
def test_appointment_instants_are_utc_with_z_on_every_route(client, people, moment):
    created = book(client, people, moment)
    assert created.status_code == 201
    expected_start = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    expected_end = (moment + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    appointment_id = created.json()["id"]

    bodies = [
        created.json(),
        client.get(f"/appointments/{appointment_id}").json(),
        client.get("/appointments").json()[0],
        client.get("/appointments?limit=5&include_details=true").json()[0],
    ]

    for body in bodies:
        assert body["starts_at"] == expected_start
        assert body["ends_at"] == expected_end
        assert body["created_at"].endswith("Z")
        assert instant(body["created_at"]).utcoffset() == timedelta(0)


def test_a_reschedule_response_and_its_stored_instant_agree_across_the_spring_change(
    client, people
):
    created = book(client, people, CHICAGO_SPRING).json()
    # 03:30 CDT the same morning: one hour of wall-clock time after 01:30 CST is two hours of UTC.
    later = datetime(2031, 3, 9, 8, 30, tzinfo=UTC)

    moved = client.put(
        f"/appointments/{created['id']}",
        json={
            "version": created["version"],
            "starts_at": later.astimezone(CDT).isoformat(),
            "ends_at": (later + timedelta(minutes=30)).astimezone(CDT).isoformat(),
            "status": "scheduled",
            "reason": "Moved",
        },
    )

    assert moved.status_code == 200
    assert moved.json()["starts_at"] == "2031-03-09T08:30:00Z"
    assert get_appointment_by_id(created["id"])["starts_at"] == later


def test_fall_back_gives_two_distinct_utc_instants_for_the_same_wall_clock_time(client, people):
    first = book(client, people, CHICAGO_FALL)  # 01:30 CDT (-05:00)
    second = book(client, people, CHICAGO_FALL + timedelta(hours=1), minutes=15)  # 01:30 CST

    assert first.status_code == second.status_code == 201
    assert first.json()["starts_at"] == "2031-11-02T06:30:00Z"
    assert second.json()["starts_at"] == "2031-11-02T07:30:00Z"


def test_offset_aware_filters_select_the_same_instants_whatever_offset_they_use(client, people):
    book(client, people, CHICAGO_SPRING)
    book(client, people, CHICAGO_SPRING + timedelta(hours=3), minutes=15)

    in_utc = client.get(
        "/appointments",
        params={"starts_from": "2031-03-09T07:00:00Z", "starts_before": "2031-03-09T09:00:00Z"},
    )
    in_cst = client.get(
        "/appointments",
        params={
            "starts_from": "2031-03-09T01:00:00-06:00",
            "starts_before": "2031-03-09T03:00:00-06:00",
        },
    )
    in_cdt_after_change = client.get(
        "/appointments",
        params={
            "starts_from": "2031-03-09T01:00:00-06:00",
            "starts_before": "2031-03-09T04:00:00-05:00",
        },
    )

    assert [a["starts_at"] for a in in_utc.json()] == ["2031-03-09T07:30:00Z"]
    assert in_cst.json() == in_utc.json()
    assert in_cdt_after_change.json() == in_utc.json()
    assert in_utc.headers["X-Total-Count"] == "1"


def test_inputs_without_an_offset_are_still_refused(client, people):
    response = client.post(
        "/appointments",
        json={
            "patient_id": people["patient"],
            "provider_id": people["provider"],
            "starts_at": "2031-03-09T01:30:00",
            "ends_at": "2031-03-09T02:00:00",
        },
    )

    assert response.status_code == 422


def test_provider_audit_and_hl7_instants_are_utc(client, people, direct):
    provider = client.get(f"/providers/{people['provider']}").json()
    direct.execute(
        "INSERT INTO hl7_messages (sending_application, sending_facility, message_control_id, "
        "message_type, status, received_at) VALUES ('APP', 'FAC', 'CTRL-1', 'ADT^A04', "
        "'processed', %s)",
        (CHICAGO_FALL,),
    )
    book(client, people, CHICAGO_SPRING)

    hl7 = client.get("/hl7/messages").json()["items"][0]
    audit = client.get("/audit-logs").json()["items"]

    assert provider["created_at"].endswith("Z")
    assert hl7["received_at"] == "2031-11-02T06:30:00Z"
    assert audit
    assert all(item["created_at"].endswith("Z") for item in audit)
    assert all(instant(item["created_at"]).utcoffset() == timedelta(0) for item in audit)


def test_an_appointment_across_the_autumn_change_is_not_read_back_as_inverted(client, people):
    # 01:30 CDT to 01:00 CST: the end's wall-clock fields are earlier than the start's, but it is
    # 30 minutes later. Values read from a daylight-saving session share one tzinfo, which Python
    # compares by wall-clock fields; the response model must compare the instants.
    created = book(client, people, CHICAGO_FALL)

    assert created.status_code == 201
    assert created.json()["ends_at"] == "2031-11-02T07:00:00Z"
    assert client.get(f"/appointments/{created.json()['id']}").status_code == 200
    assert client.get("/appointments").status_code == 200
