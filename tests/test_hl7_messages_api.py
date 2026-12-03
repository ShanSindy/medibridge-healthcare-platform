"""GET /hl7/messages against this session's disposable database with synthetic rows."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
import routers.hl7 as hl7_router
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

PATH = "/hl7/messages"
ITEM_KEYS = [
    "id",
    "sending_application",
    "sending_facility",
    "message_type",
    "status",
    "received_at",
]
T0 = datetime(2031, 6, 1, 8, 0, tzinfo=UTC)
MAX_OFFSET = 9223372036854775807
_counter = iter(range(1, 100_000))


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
    received_at=T0,
    app="APP",
    facility="FAC",
    message_type="ADT^A04",
    status="processed",
) -> int:
    return conn.execute(
        "INSERT INTO hl7_messages (sending_application, sending_facility, message_control_id, "
        "message_type, status, received_at) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (app, facility, f"SYN-CTRL-{next(_counter)}", message_type, status, received_at),
    ).fetchone()[0]


def ids(response):
    return [item["id"] for item in response.json()["items"]]


# --- authorization -----------------------------------------------------------------------


def test_unauthenticated_is_401(client_for):
    assert client_for(None).get(PATH).status_code == 401


@pytest.mark.parametrize("role", ["clinician", "scheduler", "viewer"])
def test_denied_roles_get_403_without_a_query(role, client_for, monkeypatch):
    calls = []
    monkeypatch.setattr(hl7_router, "list_hl7_messages", lambda **kw: calls.append(kw))
    response = client_for(role).get(PATH)
    assert response.status_code == 403
    assert calls == []


def test_admin_is_allowed(admin):
    assert admin.get(PATH).status_code == 200


# --- response shape ----------------------------------------------------------------------


def test_exact_fields_and_ordering(direct, admin):
    a = add(direct, T0)
    b = add(direct, T0 + timedelta(hours=1), status="failed")
    c = add(direct, T0 + timedelta(hours=1))
    response = admin.get(PATH)
    body = response.json()
    assert list(body) == ["limit", "offset", "items"]
    assert (body["limit"], body["offset"]) == (50, 0)
    assert ids(response) == [c, b, a]
    assert all(list(item) == ITEM_KEYS for item in body["items"])
    assert "message_control_id" not in response.text
    assert "SYN-CTRL" not in response.text
    assert body["items"][1]["status"] == "failed"
    assert datetime.fromisoformat(body["items"][2]["received_at"]) == T0


def test_empty_result(admin):
    assert admin.get(PATH).json() == {"limit": 50, "offset": 0, "items": []}


# --- filters -----------------------------------------------------------------------------


def test_exact_filters_and_message_types(direct, admin):
    hit = add(direct, app="EHR", facility="NORTH", message_type="ADT^A08")
    add(direct, app="EHR", facility="SOUTH", message_type="ADT^A08")
    add(direct, app="ehr", facility="NORTH", message_type="ADT^A08")
    add(direct, app="EHR", facility="NORTH", message_type="ADT^A04")
    other = add(direct, app="EHR", facility="NORTH", message_type="OTHER")
    assert hit != other
    params = {"sending_application": "EHR", "sending_facility": "NORTH", "message_type": "ADT^A08"}
    assert ids(admin.get(PATH, params=params)) == [hit]
    assert len(ids(admin.get(PATH, params={"sending_application": "EHR"}))) == 4
    assert admin.get(PATH, params={"sending_application": "EH"}).json()["items"] == []
    for allowed in ("ADT^A04", "ADT^A08"):
        assert admin.get(PATH, params={"message_type": allowed}).status_code == 200


@pytest.mark.parametrize("payload", ["' OR '1'='1", "x'; DROP TABLE hl7_messages; --", "%", "_"])
def test_sql_like_payloads_are_inert(direct, admin, payload):
    add(direct)
    for name in ("sending_application", "sending_facility"):
        response = admin.get(PATH, params={name: payload})
        assert response.status_code == 200
        assert response.json()["items"] == []
    assert direct.execute("SELECT count(*) FROM hl7_messages").fetchone()[0] == 1


def test_received_bounds_half_open_and_utc_normalized(direct, admin):
    add(direct, T0 - timedelta(seconds=1))
    at_start = add(direct, T0)
    inside = add(direct, T0 + timedelta(minutes=30))
    add(direct, T0 + timedelta(hours=1))
    plus5 = timezone(timedelta(hours=5))
    params = {
        "received_from": T0.astimezone(plus5).isoformat(),
        "received_to": (T0 + timedelta(hours=1)).astimezone(plus5).isoformat(),
    }
    response = admin.get(PATH, params=params)
    assert response.status_code == 200
    assert ids(response) == [inside, at_start]


def test_stable_paging_with_equal_timestamps(direct, admin):
    created = [add(direct, T0) for _ in range(5)]
    pages = [ids(admin.get(PATH, params={"limit": 2, "offset": o})) for o in (0, 2, 4)]
    assert [i for page in pages for i in page] == sorted(created, reverse=True)


def test_sender_length_policy_is_100(direct, admin):
    add(direct, app="a" * 100)
    assert len(ids(admin.get(PATH, params={"sending_application": "a" * 100}))) == 1


# --- validation --------------------------------------------------------------------------

SAME = "2031-06-01T08:00:00+00:00"


@pytest.mark.parametrize(
    "params",
    [
        {"received_from": "2031-06-01T08:00:00"},
        {"received_to": "2031-06-01T08:00:00"},
        {"received_from": "garbage"},
        {"received_from": SAME, "received_to": SAME},
        {"received_from": "2031-06-02T00:00:00+00:00", "received_to": SAME},
        {"received_from": "0001-01-01T00:00:00+05:00"},
        {"received_to": "9999-12-31T23:59:59-05:00"},
        {"message_type": "ADT^A01"},
        {"message_type": "adt^a04"},
        {"message_type": ""},
        {"sending_application": ""},
        {"sending_application": "a" * 101},
        {"sending_facility": ""},
        {"sending_facility": "a" * 101},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": MAX_OFFSET + 1},
    ],
)
def test_invalid_values_are_422(admin, params):
    assert admin.get(PATH, params=params).status_code == 422, params


def test_year_extremes_with_utc_do_not_error(admin):
    for params in (
        {"received_from": "0001-01-01T00:00:00+00:00"},
        {"received_to": "9999-12-31T23:59:59+00:00"},
    ):
        assert admin.get(PATH, params=params).status_code == 200


def test_max_offset_and_limit_accepted(admin):
    assert admin.get(PATH, params={"offset": MAX_OFFSET, "limit": 100}).status_code == 200


def test_service_value_error_becomes_422_without_stored_data(direct, admin):
    add(direct, app="stored-marker-value")
    response = admin.get(PATH, params={"received_from": SAME, "received_to": SAME})
    assert response.status_code == 422
    assert "stored-marker-value" not in response.text


def test_openapi_declares_typed_schema():
    schema = main.app.openapi()
    operation = schema["paths"][PATH]["get"]
    ref = operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/HL7MessageList")
    components = schema["components"]["schemas"]
    assert list(components["HL7MessageItem"]["properties"]) == ITEM_KEYS
    names = {p["name"] for p in operation["parameters"]}
    assert names == {
        "limit",
        "offset",
        "sending_application",
        "sending_facility",
        "message_type",
        "received_from",
        "received_to",
    }
