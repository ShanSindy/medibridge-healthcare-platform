"""
GET /audit-logs against this session's disposable database with synthetic rows.

The unfiltered characterization test was written and run against the code as it was before
the filters were added; it must keep passing unchanged.
"""

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
import routers.audit_logs as audit_router
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

PATH = "/audit-logs"
ITEM_KEYS = ["id", "user_id", "action", "resource_type", "resource_id", "outcome", "created_at"]
T0 = datetime(2031, 5, 1, 12, 0, tzinfo=UTC)
OFFSET_FORMAT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?[+-]\d\d:\d\d")
MAX_INT = 2147483647
MAX_OFFSET = 9223372036854775807


def _user(role: str) -> dict:
    return {
        "id": None,
        "username": f"synthetic.{role}",
        "email": f"{role}@example.org",
        "role": role,
        "is_active": True,
    }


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
def admin(client_for):
    return client_for("admin")


def add(
    conn,
    created_at=T0,
    action="a.one",
    resource_type="rt",
    resource_id="r1",
    outcome="success",
    user_id=None,
    details=None,
) -> int:
    return conn.execute(
        "INSERT INTO audit_logs (user_id, action, resource_type, resource_id, outcome, "
        "details, created_at) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING id",
        (user_id, action, resource_type, resource_id, outcome, details, created_at),
    ).fetchone()[0]


def make_user(conn, n) -> int:
    return conn.execute(
        "INSERT INTO users (username, email, password_hash, role) "
        "VALUES (%s, %s, 'x', 'admin') RETURNING id",
        (f"synthetic-audit-api-{n}", f"synthetic-audit-api-{n}@example.invalid"),
    ).fetchone()[0]


def ids(response):
    return [item["id"] for item in response.json()["items"]]


# --- characterization: unfiltered behavior (written against the pre-change code) ---------


def test_unfiltered_characterization(direct, admin):
    user = make_user(direct, 1)
    old = add(direct, T0, action="old", user_id=user, details='{"secret": "x"}')
    tie_a = add(direct, T0 + timedelta(hours=1), action="tie", resource_id=None)
    tie_b = add(direct, T0 + timedelta(hours=1), action="tie", outcome="failure")

    response = admin.get(PATH)

    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["limit", "offset", "items"]
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [tie_b, tie_a, old]
    assert all(list(item) == ITEM_KEYS for item in body["items"])
    assert "details" not in response.text
    first, second, third = body["items"]
    assert type(first["id"]) is int
    assert first["user_id"] is None
    assert first["action"] == "tie"
    assert first["resource_type"] == "rt"
    assert first["resource_id"] == "r1"
    assert first["outcome"] == "failure"
    assert second["resource_id"] is None
    assert third["user_id"] == user
    assert type(third["user_id"]) is int
    # ISO 8601 with a numeric offset (the session's time zone), never "Z".
    for item, expected in ((third, T0), (first, T0 + timedelta(hours=1))):
        assert OFFSET_FORMAT.fullmatch(item["created_at"])
        assert datetime.fromisoformat(item["created_at"]) == expected


def test_unfiltered_paging_and_empty(direct, admin):
    assert admin.get(PATH).json() == {"limit": 50, "offset": 0, "items": []}
    for n in range(3):
        add(direct, T0 + timedelta(minutes=n))
    body = admin.get(PATH, params={"limit": 2, "offset": 1}).json()
    assert (body["limit"], body["offset"], len(body["items"])) == (2, 1, 2)


# --- authorization -----------------------------------------------------------------------


def test_unauthenticated_is_401(client_for):
    response = client_for(None).get(PATH)
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["clinician", "scheduler", "viewer"])
def test_denied_roles_get_403_without_a_query(role, client_for, monkeypatch):
    calls = []
    monkeypatch.setattr(audit_router, "get_audit_logs", lambda **kw: calls.append(kw) or [])
    response = client_for(role).get(PATH, params={"action": "x"})
    assert response.status_code == 403
    assert calls == []


def test_admin_is_allowed(admin):
    assert admin.get(PATH).status_code == 200


# --- filters -----------------------------------------------------------------------------


def test_each_filter_alone(direct, admin):
    user = make_user(direct, 2)
    target = add(
        direct,
        T0 + timedelta(hours=5),
        action="patient.read",
        resource_type="patient",
        resource_id="42",
        outcome="failure",
        user_id=user,
    )
    other = add(direct, T0 + timedelta(hours=1))
    cases = [
        ({"action": "patient.read"}, [target]),
        ({"resource_type": "patient"}, [target]),
        ({"resource_id": "42"}, [target]),
        ({"outcome": "failure"}, [target]),
        ({"user_id": user}, [target]),
        ({"created_from": (T0 + timedelta(hours=2)).isoformat()}, [target]),
        ({"created_to": (T0 + timedelta(hours=2)).isoformat()}, [other]),
    ]
    for params, expected in cases:
        response = admin.get(PATH, params=params)
        assert response.status_code == 200, params
        assert ids(response) == expected, params


def test_filters_are_and_combined(direct, admin):
    user = make_user(direct, 3)
    hit = add(direct, action="x", resource_type="t", resource_id="1", user_id=user)
    add(direct, action="x", resource_type="t", resource_id="2", user_id=user)
    add(direct, action="y", resource_type="t", resource_id="1", user_id=user)
    add(direct, action="x", resource_type="t", resource_id="1", outcome="failure", user_id=user)
    params = {
        "action": "x",
        "resource_type": "t",
        "resource_id": "1",
        "outcome": "success",
        "user_id": user,
    }
    assert ids(admin.get(PATH, params=params)) == [hit]


def test_exact_and_case_sensitive(direct, admin):
    lower = add(direct, action="patient.read", resource_id="abc")
    add(direct, action="Patient.Read", resource_id="ABC")
    assert ids(admin.get(PATH, params={"action": "patient.read"})) == [lower]
    assert ids(admin.get(PATH, params={"resource_id": "abc"})) == [lower]
    assert ids(admin.get(PATH, params={"action": "patient"})) == []
    assert ids(admin.get(PATH, params={"action": "patient.%"})) == []


@pytest.mark.parametrize("payload", ["' OR '1'='1", "x'; DROP TABLE audit_logs; --", "%", "_"])
def test_sql_like_payloads_are_inert(direct, admin, payload):
    add(direct)
    for name in ("action", "resource_type", "resource_id"):
        response = admin.get(PATH, params={name: payload})
        assert response.status_code == 200
        assert response.json()["items"] == []
    assert direct.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 1


def test_items_never_include_details(direct, admin):
    add(direct, details='{"secret": "hidden-value"}')
    response = admin.get(PATH)
    assert "hidden-value" not in response.text
    assert list(response.json()["items"][0]) == ITEM_KEYS


def test_created_bounds_are_half_open_and_utc_normalized(direct, admin):
    before = add(direct, T0 - timedelta(seconds=1))
    at_start = add(direct, T0)
    inside = add(direct, T0 + timedelta(minutes=30))
    at_end = add(direct, T0 + timedelta(hours=1))
    plus5 = timezone(timedelta(hours=5))
    start = T0.astimezone(plus5).isoformat()
    end = (T0 + timedelta(hours=1)).astimezone(plus5).isoformat()
    response = admin.get(PATH, params={"created_from": start, "created_to": end})
    assert response.status_code == 200
    assert ids(response) == [inside, at_start]
    assert before not in ids(response)
    assert at_end not in ids(response)


def test_empty_result(direct, admin):
    add(direct)
    assert admin.get(PATH, params={"action": "nothing"}).json() == {
        "limit": 50,
        "offset": 0,
        "items": [],
    }


def test_stable_paging_with_equal_timestamps(direct, admin):
    created = [add(direct, T0) for _ in range(5)]
    expected = sorted(created, reverse=True)
    pages = [ids(admin.get(PATH, params={"limit": 2, "offset": o})) for o in (0, 2, 4)]
    assert [i for page in pages for i in page] == expected


# --- validation --------------------------------------------------------------------------

SAME = "2031-05-01T12:00:00+00:00"


@pytest.mark.parametrize(
    "params",
    [
        {"created_from": "2031-05-01T12:00:00"},
        {"created_to": "2031-05-01T12:00:00"},
        {"created_from": "garbage"},
        {"created_from": SAME, "created_to": SAME},
        {"created_from": "2031-05-02T00:00:00+00:00", "created_to": SAME},
        {"created_from": "0001-01-01T00:00:00+05:00"},
        {"created_to": "9999-12-31T23:59:59-05:00"},
        {"outcome": "SUCCESS"},
        {"outcome": "other"},
        {"action": ""},
        {"action": "a" * 101},
        {"resource_type": ""},
        {"resource_type": "a" * 101},
        {"resource_id": ""},
        {"resource_id": "a" * 101},
        {"user_id": 0},
        {"user_id": 2147483648},
        {"user_id": "true"},
        {"user_id": "abc"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": MAX_OFFSET + 1},
    ],
)
def test_invalid_values_are_422(admin, params):
    response = admin.get(PATH, params=params)
    assert response.status_code == 422, params


def test_year_extremes_with_utc_do_not_error(admin):
    for params in (
        {"created_from": "0001-01-01T00:00:00+00:00"},
        {"created_to": "9999-12-31T23:59:59+00:00"},
    ):
        assert admin.get(PATH, params=params).status_code == 200


def test_integer_and_text_bounds_accepted(direct, admin):
    add(direct, resource_id="a" * 100)
    assert len(admin.get(PATH, params={"resource_id": "a" * 100}).json()["items"]) == 1
    for value in (1, MAX_INT):
        assert admin.get(PATH, params={"user_id": value}).status_code == 200
    assert admin.get(PATH, params={"offset": MAX_OFFSET}).status_code == 200
    assert admin.get(PATH, params={"limit": 100}).status_code == 200


def test_validation_detail_has_no_stored_data(direct, admin):
    add(direct, action="stored-marker-value")
    response = admin.get(PATH, params={"created_from": SAME, "created_to": SAME})
    assert response.status_code == 422
    assert "stored-marker-value" not in response.text


def test_openapi_declares_typed_schema():
    schema = main.app.openapi()
    operation = schema["paths"][PATH]["get"]
    ref = operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/AuditLogList")
    components = schema["components"]["schemas"]
    assert set(components["AuditLogList"]["properties"]) == {"limit", "offset", "items"}
    assert list(components["AuditLogItem"]["properties"]) == ITEM_KEYS
    names = {p["name"] for p in operation["parameters"]}
    assert {"action", "resource_type", "resource_id", "outcome", "user_id"} <= names
    assert {"created_from", "created_to"} <= names
