"""
Dashboard API (GET /dashboard/summary and GET /dashboard/trends) against this session's
disposable database.

Expected values are written out from the synthetic rows below. The clock is fixed
(FIXED, in UTC) by replacing the router's datetime, so every window is exact.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import dashboard_service
import db_engine
import main
import routers.dashboard as dashboard_router
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

FIXED = datetime(2026, 6, 15, 12, 30, 45, 123456, tzinfo=UTC)
TODAY = FIXED.date()
SUMMARY = "/dashboard/summary"
TRENDS = "/dashboard/trends"

SUMMARY_KEYS = {
    "admin": {"as_of", "patients", "providers", "appointments", "hl7"},
    "clinician": {"as_of", "patients", "providers", "appointments"},
}
TRENDS_KEYS = {
    "admin": {"as_of", "window", "appointments", "providers", "hl7"},
    "clinician": {"as_of", "window", "appointments", "providers"},
}


def _user(role: str) -> dict:
    return {
        "id": None,
        "username": f"synthetic.{role}",
        "email": f"{role}@example.org",
        "role": role,
        "is_active": True,
    }


def at(value: datetime):
    """A datetime class whose now() returns `value` and counts its calls."""

    class Clock(datetime):
        calls = 0

        @classmethod
        def now(cls, tz=None):
            cls.calls += 1
            return value

    return Clock


# --- fixtures ----------------------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def client_for():
    previous = dict(main.app.dependency_overrides)

    def make(role: str | None) -> TestClient:
        main.app.dependency_overrides.pop(get_current_user, None)
        if role is not None:
            main.app.dependency_overrides[get_current_user] = lambda: _user(role)
        return TestClient(main.app, raise_server_exceptions=False)

    try:
        yield make
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def clock(monkeypatch):
    def install(value: datetime = FIXED):
        fake = at(value)
        monkeypatch.setattr(dashboard_router, "datetime", fake)
        return fake

    install()
    return install


@pytest.fixture
def admin(client_for):
    return client_for("admin")


# --- synthetic rows ----------------------------------------------------------------------


def add_patient(conn, dob=date(1990, 1, 1), gender="female") -> int:
    return conn.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES ('Syn', 'Patient', %s, %s) RETURNING id",
        (dob, gender),
    ).fetchone()[0]


def add_provider(conn, created_at=None) -> int:
    return conn.execute(
        "INSERT INTO providers (first_name, last_name, specialty, created_at) "
        "VALUES ('Syn', 'Provider', 'Cardiology', COALESCE(%s, CURRENT_TIMESTAMP)) RETURNING id",
        (created_at,),
    ).fetchone()[0]


class Scene:
    """One patient and provider that appointments hang from (one-microsecond appointments)."""

    def __init__(self, conn):
        self.conn = conn
        self.patient = add_patient(conn)
        self.provider = add_provider(conn)

    def appointment(self, starts_at: datetime, status="scheduled"):
        self.conn.execute(
            "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, status) "
            "VALUES (%s, %s, %s, %s, %s)",
            (self.patient, self.provider, starts_at, starts_at + timedelta(microseconds=1), status),
        )


_control = iter(range(1, 10_000))


def add_hl7(conn, message_type="ADT^A04", received_at=FIXED, status="processed"):
    conn.execute(
        "INSERT INTO hl7_messages (sending_application, sending_facility, message_control_id, "
        "message_type, status, received_at) VALUES ('app', 'fac', %s, %s, %s, %s)",
        (f"c{next(_control)}", message_type, status, received_at),
    )


def get(client, path, **params):
    return client.get(path, params=params)


# --- authorization and response contracts ------------------------------------------------


@pytest.mark.parametrize("path", [SUMMARY, TRENDS])
@pytest.mark.parametrize(
    ("role", "status"),
    [("admin", 200), ("clinician", 200), ("scheduler", 403), ("viewer", 403), (None, 401)],
)
def test_role_matrix(client_for, clock, path, role, status):
    response = get(client_for(role), path)
    assert response.status_code == status, response.text
    if status == 403:
        assert response.json() == {"detail": "Insufficient permissions"}
    if status == 401:
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("role", ["admin", "clinician"])
def test_summary_key_sets(client_for, clock, role):
    body = get(client_for(role), SUMMARY).json()
    assert set(body) == SUMMARY_KEYS[role]
    assert set(body.get("patients", {})) == {"total", "by_gender", "age_bands"}
    assert set(body["appointments"]) == {"today", "upcoming_scheduled_7_days", "by_status"}
    assert set(body["providers"]) == {"total"}
    if role == "admin":
        assert set(body["hl7"]) == {"processed_today", "processed_total", "by_message_type"}


@pytest.mark.parametrize("role", ["admin", "clinician"])
def test_trends_key_sets(client_for, clock, role):
    body = get(client_for(role), TRENDS).json()
    assert set(body) == TRENDS_KEYS[role]
    assert set(body["window"]) == {"from", "to", "days", "timezone"}
    assert set(body["appointments"]["series"][0]) == {"date", "scheduled", "completed", "cancelled"}
    assert set(body["providers"]["series"][0]) == {"date", "created"}
    if role == "admin":
        assert set(body["hl7"]["series"][0]) == {"date", "processed"}
    assert "patients" not in body


def test_clinician_never_runs_hl7_sql(client_for, clock, direct, monkeypatch):
    Scene(direct).appointment(FIXED)
    add_hl7(direct)
    statements = []
    engine = db_engine.get_engine()

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    def refuse(*args, **kwargs):
        raise AssertionError("hl7 query must not run for a clinician")

    monkeypatch.setattr(dashboard_service, "hl7_summary", refuse)
    monkeypatch.setattr(dashboard_service, "hl7_series", refuse)
    event.listen(engine, "before_cursor_execute", record)
    try:
        client = client_for("clinician")
        assert get(client, SUMMARY).status_code == 200
        assert get(client, TRENDS).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert any("appointments" in s for s in statements)
    assert not any("hl7_messages" in s for s in statements)


def test_service_queries_only_visible_sections(direct):
    class Spy:
        def execute(self, statement):
            raise AssertionError("no SQL expected")

    result = dashboard_service.get_summary(Spy(), FIXED, frozenset())
    assert result == {"as_of": "2026-06-15T12:30:45.123456Z"}
    trends = dashboard_service.get_trends(Spy(), FIXED, TODAY, TODAY, frozenset())
    assert set(trends) == {"as_of", "window"}


# --- empty database ----------------------------------------------------------------------


def test_empty_database_summary(admin, clock):
    response = get(admin, SUMMARY)
    assert response.status_code == 200
    assert response.json() == {
        "as_of": "2026-06-15T12:30:45.123456Z",
        "patients": {
            "total": 0,
            "by_gender": {"male": 0, "female": 0, "other": 0, "unknown": 0, "unrecognized": 0},
            "age_bands": {"0-17": 0, "18-39": 0, "40-64": 0, "65+": 0, "invalid_dob": 0},
        },
        "providers": {"total": 0},
        "appointments": {
            "today": {"scheduled": 0, "completed": 0, "cancelled": 0},
            "upcoming_scheduled_7_days": 0,
            "by_status": {"scheduled": 0, "completed": 0, "cancelled": 0},
        },
        "hl7": {
            "processed_today": 0,
            "processed_total": 0,
            "by_message_type": {"ADT^A04": 0, "ADT^A08": 0, "unrecognized": 0},
        },
    }


def test_empty_database_trends_are_zero_filled(admin, clock):
    body = get(admin, TRENDS).json()
    assert body["window"] == {
        "from": "2026-05-17",
        "to": "2026-06-15",
        "days": 30,
        "timezone": "UTC",
    }
    for section, zero in (
        ("appointments", {"scheduled": 0, "completed": 0, "cancelled": 0}),
        ("providers", {"created": 0}),
        ("hl7", {"processed": 0}),
    ):
        series = body[section]["series"]
        assert [row["date"] for row in series] == [
            (date(2026, 5, 17) + timedelta(days=i)).isoformat() for i in range(30)
        ]
        assert all({k: v for k, v in row.items() if k != "date"} == zero for row in series)


# --- distributions -----------------------------------------------------------------------


def test_distributions_reconcile_to_totals(admin, clock, direct):
    for gender, dob in [
        ("male", date(1950, 1, 1)),
        ("female", date(1990, 1, 1)),
        ("other", date(2015, 1, 1)),
        ("unknown", date(2030, 1, 1)),
        ("nonbinary", date(1980, 1, 1)),
        ("female", date(1970, 1, 1)),
    ]:
        add_patient(direct, dob, gender)
    scene = Scene(direct)  # adds a seventh patient and the first provider
    add_provider(direct)
    for hours, status in [
        (-1, "completed"),
        (5, "scheduled"),
        (30, "cancelled"),
        (1000, "scheduled"),
    ]:
        scene.appointment(FIXED + timedelta(hours=hours), status)
    for kind in ("ADT^A04", "ADT^A04", "ADT^A08", "ORU^R01"):
        add_hl7(direct, kind)
    add_hl7(direct, "ADT^A04", status="failed")

    body = get(admin, SUMMARY).json()
    patients = body["patients"]
    assert patients["total"] == 7
    assert patients["by_gender"] == {
        "male": 1, "female": 3, "other": 1, "unknown": 1, "unrecognized": 1,
    }  # fmt: skip
    assert sum(patients["by_gender"].values()) == patients["total"]
    assert patients["age_bands"] == {"0-17": 1, "18-39": 2, "40-64": 2, "65+": 1, "invalid_dob": 1}
    assert sum(patients["age_bands"].values()) == patients["total"]
    assert body["providers"] == {"total": 2}
    assert body["appointments"]["by_status"] == {"scheduled": 2, "completed": 1, "cancelled": 1}
    assert body["appointments"]["today"] == {"scheduled": 1, "completed": 1, "cancelled": 0}
    assert body["appointments"]["upcoming_scheduled_7_days"] == 1
    assert body["hl7"] == {
        "processed_today": 4,
        "processed_total": 4,
        "by_message_type": {"ADT^A04": 2, "ADT^A08": 1, "unrecognized": 1},
    }


def test_unexpected_stored_hl7_type_is_unrecognized(admin, clock, direct):
    add_hl7(direct, "ZZZ^Z99")
    add_hl7(direct, "adt^a04")
    by_type = get(admin, SUMMARY).json()["hl7"]["by_message_type"]
    assert by_type == {"ADT^A04": 0, "ADT^A08": 0, "unrecognized": 2}


# --- age ---------------------------------------------------------------------------------

D = date.fromisoformat


@pytest.mark.parametrize(
    ("as_of", "dob", "band"),
    [
        ("2026-06-15", "2008-06-15", "18-39"),  # 18th birthday today
        ("2026-06-15", "2008-06-16", "0-17"),  # birthday tomorrow: still 17
        ("2026-06-15", "2026-06-15", "0-17"),  # born today
        ("2026-06-15", "2026-06-16", "invalid_dob"),  # born in the future
        ("2026-06-15", "1986-06-15", "40-64"),
        ("2026-06-15", "1986-06-16", "18-39"),
        ("2026-06-15", "1961-06-15", "65+"),
        ("2026-06-15", "1961-06-16", "40-64"),
        ("2026-06-15", "1900-01-01", "65+"),
        # Feb 29 births reach the birthday on Mar 1 in non-leap years.
        ("2026-02-28", "2008-02-29", "0-17"),
        ("2026-03-01", "2008-02-29", "18-39"),
        ("2029-02-28", "1964-02-29", "40-64"),
        ("2029-03-01", "1964-02-29", "65+"),
        # ... and on Feb 29 itself in leap years.
        ("2028-02-28", "1988-02-29", "18-39"),
        ("2028-02-29", "1988-02-29", "40-64"),
        ("2028-02-29", "2010-02-28", "18-39"),
        ("2028-02-29", "2010-03-01", "0-17"),
    ],
)
def test_age_bands(admin, clock, direct, as_of, dob, band):
    clock(datetime.combine(D(as_of), FIXED.timetz()))
    add_patient(direct, D(dob))
    bands = get(admin, SUMMARY).json()["patients"]["age_bands"]
    assert bands == {k: int(k == band) for k in ("0-17", "18-39", "40-64", "65+", "invalid_dob")}


# --- as_of, UTC and half-open windows -----------------------------------------------------


@pytest.mark.parametrize("path", [SUMMARY, TRENDS])
def test_as_of_is_captured_once(admin, clock, monkeypatch, path):
    fake = clock()

    class NoClock(datetime):
        @classmethod
        def now(cls, tz=None):
            raise AssertionError("the service must not read the clock")

    monkeypatch.setattr(dashboard_service, "datetime", NoClock)
    body = get(admin, path).json()
    assert fake.calls == 1
    assert body["as_of"] == "2026-06-15T12:30:45.123456Z"


def test_as_of_keeps_microseconds_and_z(admin, clock):
    clock(datetime(2026, 6, 15, 1, 2, 3, tzinfo=UTC))
    assert get(admin, SUMMARY).json()["as_of"] == "2026-06-15T01:02:03.000000Z"


def test_today_window_is_half_open_in_utc(admin, clock, direct):
    scene = Scene(direct)
    for moment in [
        datetime(2026, 6, 14, 23, 59, 59, 999999, tzinfo=UTC),  # yesterday
        datetime(2026, 6, 15, 0, 0, tzinfo=UTC),  # midnight: today
        datetime(2026, 6, 15, 23, 59, 59, 999999, tzinfo=UTC),  # today
        datetime(2026, 6, 16, 0, 0, tzinfo=UTC),  # next midnight: tomorrow
        datetime.fromisoformat("2026-06-15T23:30:00-05:00"),  # 2026-06-16 04:30 UTC
    ]:
        scene.appointment(moment)
        add_hl7(direct, received_at=moment)
    body = get(admin, SUMMARY).json()
    assert body["appointments"]["today"]["scheduled"] == 2
    assert body["hl7"]["processed_today"] == 2
    assert body["hl7"]["processed_total"] == 5


def test_upcoming_window_is_half_open(admin, clock, direct):
    scene = Scene(direct)
    one = timedelta(microseconds=1)
    for moment in [
        FIXED - one,  # before as_of: excluded
        FIXED,  # exactly as_of: included
        FIXED + timedelta(hours=168) - one,  # included
        FIXED + timedelta(hours=168),  # exactly as_of + 168 h: excluded
    ]:
        scene.appointment(moment)
    scene.appointment(FIXED + timedelta(hours=2), "completed")  # not scheduled: excluded
    body = get(admin, SUMMARY).json()
    assert body["appointments"]["upcoming_scheduled_7_days"] == 2


# --- trends ------------------------------------------------------------------------------


def series_of(body, section):
    return {
        row["date"]: {k: v for k, v in row.items() if k != "date"}
        for row in body[section]["series"]
    }


def test_trend_series_group_by_utc_day_with_half_open_boundaries(admin, clock, direct):
    scene = Scene(direct)
    boundary = [
        (datetime(2026, 6, 12, 23, 59, 59, 999999, tzinfo=UTC), "2026-06-12"),  # outside
        (datetime(2026, 6, 13, 0, 0, tzinfo=UTC), "2026-06-13"),
        (datetime(2026, 6, 13, 23, 59, 59, 999999, tzinfo=UTC), "2026-06-13"),
        (datetime(2026, 6, 14, 0, 0, tzinfo=UTC), "2026-06-14"),
        (datetime.fromisoformat("2026-06-13T20:00:00-05:00"), "2026-06-14"),  # 01:00 UTC
        (datetime(2026, 6, 15, 20, 0, tzinfo=UTC), "2026-06-15"),  # later today, after as_of
        (datetime(2026, 6, 16, 0, 0, tzinfo=UTC), "2026-06-16"),  # outside
    ]
    for moment, _ in boundary:
        scene.appointment(moment, "completed")
        add_hl7(direct, received_at=moment)
        add_provider(direct, created_at=moment)
    scene.appointment(datetime(2026, 6, 13, 9, 0, tzinfo=UTC), "cancelled")
    add_hl7(direct, received_at=datetime(2026, 6, 13, 9, 0, tzinfo=UTC), status="failed")

    body = get(admin, TRENDS, **{"from": "2026-06-13", "to": "2026-06-15"}).json()
    assert body["window"] == {
        "from": "2026-06-13",
        "to": "2026-06-15",
        "days": 3,
        "timezone": "UTC",
    }
    done = {"scheduled": 0, "cancelled": 0}
    assert series_of(body, "appointments") == {
        "2026-06-13": {**done, "completed": 2, "cancelled": 1},
        "2026-06-14": {**done, "completed": 2},
        "2026-06-15": {**done, "completed": 1},
    }
    assert series_of(body, "hl7") == {
        "2026-06-13": {"processed": 2},
        "2026-06-14": {"processed": 2},
        "2026-06-15": {"processed": 1},
    }
    # Scene's own provider is created now (real clock), outside this window.
    assert series_of(body, "providers") == {
        "2026-06-13": {"created": 2},
        "2026-06-14": {"created": 2},
        "2026-06-15": {"created": 1},
    }
    assert list(series_of(body, "hl7")) == sorted(series_of(body, "hl7"))


def test_clinician_trends_have_no_hl7(client_for, clock, direct):
    add_hl7(direct)
    body = get(client_for("clinician"), TRENDS).json()
    assert "hl7" not in body


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-06-01"},
        {"to": "2026-06-01"},
        {"from": "2026-6-01", "to": "2026-06-15"},
        {"from": "2026-06-01", "to": "2026-6-5"},
        {"from": "20260601", "to": "20260605"},
        {"from": "2026-06-01T00:00:00", "to": "2026-06-05"},
        {"from": "2026-06-01 ", "to": "2026-06-05"},
        {"from": " 2026-06-01", "to": "2026-06-05"},
        {"from": "2026-13-01", "to": "2026-06-05"},
        {"from": "2026-02-30", "to": "2026-06-05"},
        {"from": "0000-01-01", "to": "2026-06-05"},
        {"from": "", "to": ""},
        {"from": "June 1", "to": "2026-06-05"},
        {"from": "2026-06-05", "to": "2026-06-04"},  # from > to
        {"from": "2026-06-15", "to": "2026-06-16"},  # to in the future
        {"from": "2026-06-16", "to": "2026-06-16"},
        {"from": "9999-12-31", "to": "9999-12-31"},
        {"from": "2026-03-17", "to": "2026-06-15"},  # 91 days
    ],
)
def test_invalid_trend_windows_are_rejected(admin, clock, params):
    assert get(admin, TRENDS, **params).status_code == 422


def test_scheduler_gets_403_before_validation(client_for, clock):
    assert get(client_for("scheduler"), TRENDS, **{"from": "bad"}).status_code == 403


def test_ninety_day_window_is_accepted(admin, clock):
    start = TODAY - timedelta(days=89)
    response = get(admin, TRENDS, **{"from": start.isoformat(), "to": TODAY.isoformat()})
    assert response.status_code == 200
    assert response.json()["window"]["days"] == 90
    assert len(response.json()["providers"]["series"]) == 90


def test_single_day_window_ending_today(admin, clock, direct):
    Scene(direct).appointment(FIXED, "scheduled")
    response = get(admin, TRENDS, **{"from": "2026-06-15", "to": "2026-06-15"})
    assert response.status_code == 200
    body = response.json()
    assert body["window"]["days"] == 1
    assert body["appointments"]["series"] == [
        {"date": "2026-06-15", "scheduled": 1, "completed": 0, "cancelled": 0}
    ]


def test_year_one_window_validates_without_overflow(admin, clock):
    response = get(admin, TRENDS, **{"from": "0001-01-01", "to": "0001-01-03"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["window"] == {
        "from": "0001-01-01",
        "to": "0001-01-03",
        "days": 3,
        "timezone": "UTC",
    }
    assert [r["date"] for r in body["hl7"]["series"]] == ["0001-01-01", "0001-01-02", "0001-01-03"]
    assert all(r["processed"] == 0 for r in body["hl7"]["series"])
    assert all(r["created"] == 0 for r in body["providers"]["series"])


def test_resolve_window_handles_calendar_extremes():
    low = dashboard_service.resolve_window(date.min, date.min, date(2026, 6, 15))
    assert low == (date.min, date.min)
    with pytest.raises(dashboard_service.InvalidWindow):
        dashboard_service.resolve_window(date.max, date.max, date(2026, 6, 15))
    # A clock at the last day of year 9999 does not overflow either.
    assert dashboard_service.resolve_window(None, None, date.max)[1] == date.max


# --- typed response contracts ------------------------------------------------------------


def test_openapi_declares_typed_response_schemas():
    from main import app

    schema = app.openapi()
    summary = schema["paths"]["/dashboard/summary"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    trends = schema["paths"]["/dashboard/trends"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert summary["$ref"].endswith("/DashboardSummary")
    assert trends["$ref"].endswith("/DashboardTrends")

    components = schema["components"]["schemas"]
    # Sections a caller may not see are optional, so they are not required in the schema.
    assert "patients" not in components["DashboardSummary"].get("required", [])
    assert "hl7" not in components["DashboardSummary"].get("required", [])
    assert set(components["DashboardAgeBands"]["properties"]) == {
        "0-17",
        "18-39",
        "40-64",
        "65+",
        "invalid_dob",
    }
    assert set(components["DashboardMessageTypes"]["properties"]) == {
        "ADT^A04",
        "ADT^A08",
        "unrecognized",
    }


def test_authorized_empty_sections_keep_explicit_zeros(client_for, clock):
    body = get(client_for("clinician"), SUMMARY).json()
    assert body["providers"] == {"total": 0}
    assert body["appointments"] == {
        "today": {"scheduled": 0, "completed": 0, "cancelled": 0},
        "upcoming_scheduled_7_days": 0,
        "by_status": {"scheduled": 0, "completed": 0, "cancelled": 0},
    }
    assert "hl7" not in body


def test_utc_grouping_ignores_session_timezone(admin, clock, direct):
    from sqlalchemy import text

    from db_engine import read_only_connection

    # 23:30 UTC on 14 June is already 15 June in Kiritimati (UTC+14).
    Scene(direct).appointment(datetime(2026, 6, 14, 23, 30, tzinfo=UTC))
    expected = get(admin, TRENDS, **{"from": "2026-06-14", "to": "2026-06-15"}).json()

    with read_only_connection() as conn:
        conn.execute(text("SET TIME ZONE 'Pacific/Kiritimati'"))
        shifted = dashboard_service.get_trends(
            conn, FIXED, date(2026, 6, 14), date(2026, 6, 15), frozenset({"appointments"})
        )

    assert shifted["appointments"] == expected["appointments"]
    assert expected["appointments"]["series"][0]["scheduled"] == 1


def test_clock_at_calendar_maximum_does_not_overflow(admin, clock):
    clock(datetime(9999, 12, 31, 23, 30, tzinfo=UTC))

    summary = get(admin, SUMMARY)
    trends = get(admin, TRENDS)

    assert summary.status_code == 200
    assert summary.json()["as_of"] == "9999-12-31T23:30:00.000000Z"
    assert trends.status_code == 200
    assert trends.json()["window"]["to"] == "9999-12-31"
