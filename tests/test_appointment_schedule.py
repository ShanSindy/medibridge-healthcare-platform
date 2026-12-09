"""
GET /appointments schedule parameters against this session's disposable database.

Covers the date range (inclusive start, exclusive end, timezone offsets), validation,
combined filters, pagination and X-Total-Count, stable ordering, the opt-in display fields
and their permission checks, the absence of the MRN, and the number of database
statements. Authentication is overridden per test with a synthetic user of the given role;
the permission map itself (permissions.PERMISSIONS) is read, never copied.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import db_engine
import main
import permissions
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

FIELDS = {
    "id",
    "patient_id",
    "provider_id",
    "starts_at",
    "ends_at",
    "status",
    "reason",
    "created_at",
    "version",
}
DETAIL_FIELDS = {"patient_name", "provider_name", "provider_specialty"}
MRN_SYSTEM = "https://medibridge.example.org/mrn"
MRN = "SYN-SCHED-0001"
MAX_BIGINT = 9_223_372_036_854_775_807


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


def _user(role):
    return {
        "id": None,
        "username": "synthetic.schedule.user",
        "email": "schedule.user@example.org",
        "role": role,
        "is_active": True,
    }


@pytest.fixture
def as_role():
    """Returns a function that makes a TestClient acting as a user with the given role."""
    previous = dict(main.app.dependency_overrides)

    def use(role):
        main.app.dependency_overrides[get_current_user] = lambda: _user(role)
        return TestClient(main.app, raise_server_exceptions=False)

    yield use
    main.app.dependency_overrides.clear()
    main.app.dependency_overrides.update(previous)


@pytest.fixture
def client(as_role):
    return as_role("admin")


def _patient(direct, first, last):
    return direct.execute(
        "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
        "VALUES (%s, %s, '1980-01-01', 'other') RETURNING id",
        (first, last),
    ).fetchone()[0]


def _provider(direct, first, last, specialty):
    return direct.execute(
        "INSERT INTO providers (first_name, last_name, specialty) VALUES (%s, %s, %s) RETURNING id",
        (first, last, specialty),
    ).fetchone()[0]


def _appointment(direct, patient, provider, starts_at, status="scheduled"):
    return direct.execute(
        "INSERT INTO appointments (patient_id, provider_id, starts_at, ends_at, status) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (patient, provider, starts_at, starts_at + timedelta(minutes=30), status),
    ).fetchone()[0]


UTC_10 = datetime(2031, 5, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def world(direct):
    """
    Two patients (one with an MRN), two providers, and five appointments. a2 and a3 share
    a start time, so the id breaks the tie. Ids run in insertion order.
    """
    ids = {
        "p1": _patient(direct, "Rowan", "Ledger"),
        "p2": _patient(direct, "Ada", "Quill"),
        "r1": _provider(direct, "Dana", "Synthetica", "Synthetic Medicine"),
        "r2": _provider(direct, "Eli", "Placebo", "Synthetic Surgery"),
    }
    direct.execute(
        "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
        (ids["p1"], MRN_SYSTEM, MRN),
    )
    rows = [
        ("a0", "p1", "r1", datetime(2031, 5, 1, 8, 0, tzinfo=UTC), "scheduled"),
        ("a1", "p2", "r1", datetime(2031, 5, 1, 9, 0, tzinfo=UTC), "scheduled"),
        ("a2", "p1", "r2", UTC_10, "scheduled"),
        ("a3", "p2", "r1", UTC_10, "cancelled"),
        ("a4", "p2", "r2", datetime(2031, 5, 2, 6, 0, tzinfo=UTC), "scheduled"),
    ]
    for key, patient, provider, starts, status in rows:
        ids[key] = _appointment(direct, ids[patient], ids[provider], starts, status)
    return ids


@pytest.fixture
def busy(direct):
    """Thirty non-overlapping appointments for one provider, one per hour."""
    patient = _patient(direct, "Pager", "Synthetic")
    provider = _provider(direct, "Ruth", "Hourly", "Synthetic Triage")
    start = datetime(2031, 6, 1, 0, 0, tzinfo=UTC)
    return [
        _appointment(direct, patient, provider, start + timedelta(hours=hour)) for hour in range(30)
    ]


def ids_of(response):
    return [item["id"] for item in response.json()]


# --- date range ---------------------------------------------------------------------------


def test_range_start_is_inclusive_and_end_is_exclusive(client, world):
    response = client.get(
        "/appointments",
        params={"starts_from": UTC_10.isoformat(), "starts_before": "2031-05-01T11:00:00Z"},
    )

    assert response.status_code == 200
    assert ids_of(response) == [world["a2"], world["a3"]]


def test_end_at_the_start_instant_excludes_that_appointment(client, world):
    response = client.get("/appointments", params={"starts_before": UTC_10.isoformat()})

    assert ids_of(response) == [world["a0"], world["a1"]]


def test_offsets_are_compared_as_instants(client, world):
    # 12:00 at +02:00 is 10:00 UTC, so a2 and a3 start exactly at the inclusive bound.
    response = client.get("/appointments", params={"starts_from": "2031-05-01T12:00:00+02:00"})

    assert ids_of(response) == [world["a2"], world["a3"], world["a4"]]


def test_a_single_bound_is_accepted_on_its_own(client, world):
    from_only = client.get("/appointments", params={"starts_from": UTC_10.isoformat()})
    before_only = client.get("/appointments", params={"starts_before": UTC_10.isoformat()})

    assert ids_of(from_only) == [world["a2"], world["a3"], world["a4"]]
    assert ids_of(before_only) == [world["a0"], world["a1"]]


@pytest.mark.parametrize(
    "params",
    [
        {"starts_from": "2031-05-01T10:00:00"},
        {"starts_before": "2031-05-01T10:00:00"},
        {"starts_from": "2031-05-01 10:00:00", "starts_before": "2031-05-02T00:00:00Z"},
    ],
)
def test_naive_datetimes_are_rejected(client, world, params):
    response = client.get("/appointments", params=params)

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2031-05-01T11:00:00Z", "2031-05-01T10:00:00Z"),  # inverted
        ("2031-05-01T10:00:00Z", "2031-05-01T10:00:00Z"),  # empty
        ("2031-05-01T12:00:00+02:00", "2031-05-01T10:00:00Z"),  # empty across offsets
    ],
)
def test_inverted_and_empty_ranges_are_rejected(client, world, start, end):
    response = client.get("/appointments", params={"starts_from": start, "starts_before": end})

    assert response.status_code == 422


# --- combined filters ---------------------------------------------------------------------


def test_legacy_and_new_filters_combine_with_and(client, world):
    response = client.get(
        "/appointments",
        params={
            "patient_id": world["p2"],
            "provider_id": world["r1"],
            "status": "scheduled",
            "starts_from": "2031-05-01T00:00:00Z",
            "starts_before": "2031-05-02T00:00:00Z",
        },
    )

    assert response.status_code == 200
    assert ids_of(response) == [world["a1"]]
    assert response.headers["X-Total-Count"] == "1"


# --- pagination and totals -----------------------------------------------------------------


def test_pages_cover_every_match_once_in_order(client, busy):
    seen = []
    for offset in range(0, 30, 7):
        response = client.get("/appointments", params={"limit": 7, "offset": offset})
        assert response.status_code == 200
        assert response.headers["X-Total-Count"] == "30"
        seen += ids_of(response)

    assert seen == busy


def test_offset_without_limit_uses_a_page_of_25(client, busy):
    response = client.get("/appointments", params={"offset": 0})

    assert response.status_code == 200
    assert ids_of(response) == busy[:25]
    assert response.headers["X-Total-Count"] == "30"


def test_limit_without_offset_starts_at_the_first_match(client, busy):
    response = client.get("/appointments", params={"limit": 3})

    assert ids_of(response) == busy[:3]
    assert response.headers["X-Total-Count"] == "30"


def test_an_offset_past_the_end_is_empty_with_the_true_total(client, busy):
    response = client.get("/appointments", params={"limit": 5, "offset": 100})

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers["X-Total-Count"] == "30"


def test_the_largest_database_offset_is_accepted(client, busy):
    response = client.get("/appointments", params={"offset": MAX_BIGINT})

    assert response.status_code == 200
    assert response.json() == []


def test_a_range_without_pagination_returns_every_match_and_its_count(client, world):
    response = client.get("/appointments", params={"starts_from": UTC_10.isoformat()})

    assert len(response.json()) == 3
    assert response.headers["X-Total-Count"] == "3"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("limit", "0"),
        ("limit", "101"),
        ("limit", "abc"),
        ("limit", "1.5"),
        ("offset", "-1"),
        ("offset", str(MAX_BIGINT + 1)),
        ("offset", "x"),
    ],
)
def test_invalid_pagination_is_rejected(client, busy, name, value):
    response = client.get("/appointments", params={name: value})

    assert response.status_code == 422


def test_the_largest_page_is_accepted(client, busy):
    response = client.get("/appointments", params={"limit": 100})

    assert response.status_code == 200
    assert len(response.json()) == 30


# --- ordering and sort --------------------------------------------------------------------


def test_sort_by_starts_at_matches_the_default_order(client, world):
    default = client.get("/appointments", params={"starts_from": UTC_10.isoformat()})
    explicit = client.get(
        "/appointments", params={"starts_from": UTC_10.isoformat(), "sort": "starts_at"}
    )

    assert ids_of(explicit) == ids_of(default) == [world["a2"], world["a3"], world["a4"]]


def test_ties_on_start_time_break_by_id_in_every_view(client, world):
    response = client.get("/appointments", params={"sort": "starts_at", "limit": 100})

    ordered = ids_of(response)
    assert ordered.index(world["a2"]) < ordered.index(world["a3"])


@pytest.mark.parametrize("sort", ["id", "-starts_at", "patient_name", ""])
def test_unsupported_sort_values_are_rejected(client, world, sort):
    response = client.get("/appointments", params={"sort": sort})

    assert response.status_code == 422


# --- display fields ------------------------------------------------------------------------


def test_default_responses_never_carry_the_display_fields(client, world):
    plain = client.get("/appointments").json()
    ranged = client.get(
        "/appointments", params={"starts_from": UTC_10.isoformat(), "limit": 10}
    ).json()
    explicit_false = client.get("/appointments", params={"include_details": "false"}).json()

    for rows in (plain, ranged, explicit_false):
        assert all(set(item) == FIELDS for item in rows)


def test_include_details_adds_names_and_specialty(client, world):
    response = client.get(
        "/appointments", params={"include_details": "true", "starts_from": UTC_10.isoformat()}
    )

    assert response.status_code == 200
    by_id = {item["id"]: item for item in response.json()}
    assert set(by_id[world["a2"]]) == FIELDS | DETAIL_FIELDS
    assert by_id[world["a2"]]["patient_name"] == "Rowan Ledger"
    assert by_id[world["a2"]]["provider_name"] == "Eli Placebo"
    assert by_id[world["a2"]]["provider_specialty"] == "Synthetic Surgery"
    assert by_id[world["a3"]]["patient_name"] == "Ada Quill"
    assert by_id[world["a3"]]["provider_name"] == "Dana Synthetica"


def test_detail_rows_keep_the_appointment_values(client, world):
    plain = client.get("/appointments", params={"limit": 100}).json()
    detailed = client.get("/appointments", params={"limit": 100, "include_details": "true"}).json()

    for before, after in zip(plain, detailed, strict=True):
        assert {key: after[key] for key in FIELDS} == before


def test_no_mrn_appears_in_any_list_response(client, world):
    responses = [
        client.get("/appointments"),
        client.get("/appointments", params={"include_details": "true"}),
        client.get("/appointments", params={"include_details": "true", "limit": 1}),
        client.get("/appointments", params={"starts_from": "2031-05-01T00:00:00Z"}),
    ]

    for response in responses:
        assert response.status_code == 200
        assert MRN not in response.text
        assert "mrn" not in response.text.lower()


# --- authorization -------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "clinician", "scheduler"])
def test_roles_with_both_read_permissions_get_the_details(as_role, world, role):
    response = as_role(role).get("/appointments", params={"include_details": "true"})

    assert response.status_code == 200
    assert response.json()


def test_a_role_without_appointment_reads_is_refused_before_any_query(as_role, world):
    statements = _statements_during(
        lambda: as_role("viewer").get("/appointments", params={"include_details": "true"})
    )

    assert statements.result.status_code == 403
    assert statements.result.json() == {"detail": "Insufficient permissions"}
    assert statements.sql == []


def test_unauthenticated_details_request_is_refused_before_any_query(world):
    # No token: the existing authentication dependency answers 401 before the handler runs.
    client = TestClient(main.app, raise_server_exceptions=False)

    captured = _statements_during(
        lambda: client.get("/appointments", params={"include_details": "true"})
    )

    assert captured.result.status_code == 401
    assert captured.result.headers["WWW-Authenticate"] == "Bearer"
    assert captured.result.json() == {"detail": "Invalid or missing authentication credentials"}
    assert "patient_name" not in captured.result.text
    assert captured.sql == []


@pytest.mark.parametrize("permission", ["patients:read", "providers:read"])
def test_details_are_denied_when_the_permission_map_withholds_the_other_read(
    monkeypatch, as_role, world, permission
):
    # The live permission map decides: this role keeps appointments:read but loses the
    # patient or provider read.
    monkeypatch.setitem(permissions.PERMISSIONS, permission, ("admin",))
    client = as_role("clinician")

    denied = _statements_during(
        lambda: client.get("/appointments", params={"include_details": "true"})
    )
    plain = client.get("/appointments")

    assert denied.result.status_code == 403
    assert denied.result.json() == {"detail": "Insufficient permissions"}
    assert denied.sql == []
    assert "Rowan" not in denied.result.text
    assert plain.status_code == 200
    assert all(set(item) == FIELDS for item in plain.json())


# --- database behaviour --------------------------------------------------------------------


class _Captured:
    def __init__(self):
        self.result = None
        self.sql = []
        self.read_only = []


def _statements_during(call) -> _Captured:
    """Runs `call`, recording every statement the shared engine sends meanwhile."""
    engine = db_engine.get_engine()
    captured = _Captured()

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        captured.sql.append(statement)
        captured.read_only.append(conn.connection.driver_connection.read_only)

    event.listen(engine, "before_cursor_execute", before_execute)
    try:
        captured.result = call()
    finally:
        event.remove(engine, "before_cursor_execute", before_execute)
    return captured


def _data_statements(captured: _Captured) -> list[str]:
    # The engine's own per-transaction timeout statement is not part of the query shape.
    return [sql for sql in captured.sql if "set_config" not in sql]


def test_a_paged_list_takes_two_statements_however_many_rows(client, busy):
    one = _statements_during(lambda: client.get("/appointments", params={"limit": 1}))
    many = _statements_during(lambda: client.get("/appointments", params={"limit": 25}))

    assert len(ids_of(one.result)) == 1
    assert len(ids_of(many.result)) == 25
    assert len(_data_statements(one)) == len(_data_statements(many)) == 2


def test_detail_fields_add_no_statements_per_row(as_role, world):
    client = as_role("admin")
    plain = _statements_during(
        lambda: client.get("/appointments", params={"starts_from": "2031-05-01T00:00:00Z"})
    )
    detailed = _statements_during(
        lambda: client.get(
            "/appointments",
            params={"starts_from": "2031-05-01T00:00:00Z", "include_details": "true"},
        )
    )

    assert len(_data_statements(plain)) == len(_data_statements(detailed)) == 1
    assert "JOIN" in _data_statements(detailed)[0].upper()


def test_the_details_query_never_reads_identifiers(as_role, world):
    client = as_role("admin")
    captured = _statements_during(
        lambda: client.get("/appointments", params={"include_details": "true", "limit": 100})
    )

    assert captured.result.status_code == 200
    assert all("patient_identifiers" not in sql for sql in _data_statements(captured))


def test_schedule_reads_run_only_in_read_only_transactions(client, world):
    captured = _statements_during(
        lambda: client.get(
            "/appointments",
            params={"include_details": "true", "limit": 10, "starts_from": "2031-05-01T00:00:00Z"},
        )
    )

    assert captured.result.status_code == 200
    assert captured.read_only
    assert all(captured.read_only)
