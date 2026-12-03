# ruff: noqa: PT011, PT018  (ValueError is the contract; messages are not part of it)
"""
hl7_tracking.list_hl7_messages, against this session's disposable database with
synthetic rows inserted directly.
"""

import inspect
from datetime import UTC, datetime, timedelta, timezone

import pytest

import hl7_tracking
from hl7_tracking import list_hl7_messages
from tests.pg_helpers import verified_connection

KEYS = ["id", "sending_application", "sending_facility", "message_type", "status", "received_at"]
T0 = datetime(2031, 6, 1, 8, 0, tzinfo=UTC)
_counter = iter(range(1, 10_000))


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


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
        (app, facility, f"SYN-{next(_counter)}", message_type, status, received_at),
    ).fetchone()[0]


def ids(result):
    return [item["id"] for item in result["items"]]


def test_empty_and_envelope(direct):
    assert list_hl7_messages() == {"limit": 50, "offset": 0, "items": []}


def test_default_ordering_and_fields(direct):
    a = add(direct, T0)
    b = add(direct, T0 + timedelta(hours=1), status="failed")
    c = add(direct, T0 + timedelta(hours=1))
    result = list_hl7_messages()
    assert list(result) == ["limit", "offset", "items"]
    assert ids(result) == [c, b, a]
    assert all(list(item) == KEYS for item in result["items"])
    assert "message_control_id" not in result["items"][0]
    assert result["items"][1]["status"] == "failed"
    assert result["items"][2]["received_at"] == T0


def test_pagination_stable_with_equal_received_at(direct):
    made = [add(direct) for _ in range(5)]
    expected = list(reversed(made))
    pages = [list_hl7_messages(2, off) for off in (0, 2, 4)]
    assert [ids(p) for p in pages] == [expected[:2], expected[2:4], expected[4:]]
    assert pages[1]["limit"] == 2 and pages[1]["offset"] == 2
    assert list_hl7_messages(2, 6)["items"] == []


@pytest.mark.parametrize("limit", [0, -1, 101, True, "5", 1.5, None])
def test_limit_rejected(limit):
    with pytest.raises(ValueError):
        list_hl7_messages(limit=limit)


@pytest.mark.parametrize("limit", [1, 100])
def test_limit_bounds_accepted(limit):
    assert list_hl7_messages(limit=limit)["limit"] == limit


@pytest.mark.parametrize("offset", [-1, 9223372036854775808, True, "0", 1.0, None])
def test_offset_rejected(offset):
    with pytest.raises(ValueError):
        list_hl7_messages(offset=offset)


def test_offset_maximum_accepted(direct):
    result = list_hl7_messages(offset=9223372036854775807)
    assert result["items"] == [] and result["offset"] == 9223372036854775807


COLUMN_ARG = {"sending_application": "app", "sending_facility": "facility"}


@pytest.mark.parametrize("name", ["sending_application", "sending_facility"])
def test_sender_exact_match_case_sensitive(direct, name):
    hit = add(direct, **{COLUMN_ARG[name]: "Mixed"})
    add(direct, **{COLUMN_ARG[name]: "mixed"})
    assert ids(list_hl7_messages(**{name: "Mixed"})) == [hit]
    assert list_hl7_messages(**{name: "Mix"})["items"] == []
    assert list_hl7_messages(**{name: "MIXED"})["items"] == []


@pytest.mark.parametrize("name", ["sending_application", "sending_facility"])
@pytest.mark.parametrize("payload", ["x' OR '1'='1", "x'; DROP TABLE hl7_messages; --", "%", "_"])
def test_sender_sql_like_payloads_are_literal(direct, name, payload):
    add(direct)
    assert list_hl7_messages(**{name: payload})["items"] == []
    assert direct.execute("SELECT count(*) FROM hl7_messages").fetchone()[0] == 1
    hit = add(direct, **{COLUMN_ARG[name]: payload})
    assert ids(list_hl7_messages(**{name: payload})) == [hit]


@pytest.mark.parametrize("name", ["sending_application", "sending_facility"])
def test_sender_length_and_emptiness(direct, name):
    for bad in ("", "a" * 101, 5):
        with pytest.raises(ValueError):
            list_hl7_messages(**{name: bad})
    assert list_hl7_messages(**{name: "a" * 100})["items"] == []
    assert list_hl7_messages(**{name: " "})["items"] == []  # no trimming


def test_senders_and_type_combine_with_and(direct):
    hit = add(direct, app="A", facility="F", message_type="ADT^A08")
    add(direct, app="A", facility="G", message_type="ADT^A08")
    add(direct, app="A", facility="F", message_type="ADT^A04")
    result = list_hl7_messages(
        sending_application="A", sending_facility="F", message_type="ADT^A08"
    )
    assert ids(result) == [hit]


def test_message_type_allowed_set(direct):
    a04 = add(direct, message_type="ADT^A04")
    a08 = add(direct, message_type="ADT^A08")
    assert ids(list_hl7_messages(message_type="ADT^A04")) == [a04]
    assert ids(list_hl7_messages(message_type="ADT^A08")) == [a08]
    for bad in ("", "adt^a04", "ADT^A01", "ADT", "ADT^A04 ", 5):
        with pytest.raises(ValueError):
            list_hl7_messages(message_type=bad)


def test_half_open_time_boundaries(direct):
    lo = add(direct, T0)
    mid = add(direct, T0 + timedelta(hours=1))
    hi = add(direct, T0 + timedelta(hours=2))
    result = list_hl7_messages(received_from=T0, received_to=T0 + timedelta(hours=2))
    assert ids(result) == [mid, lo]
    assert ids(list_hl7_messages(received_from=T0 + timedelta(hours=2))) == [hi]
    assert ids(list_hl7_messages(received_to=T0)) == []
    plus5 = timezone(timedelta(hours=5))
    assert ids(
        list_hl7_messages(received_from=T0.astimezone(plus5), received_to=T0 + timedelta(days=1))
    ) == [
        hi,
        mid,
        lo,
    ]


def test_time_bounds_validation():
    aware = datetime(2031, 1, 1, tzinfo=UTC)
    naive = datetime(2031, 1, 1)
    for kwargs in (
        {"received_from": naive},
        {"received_to": naive},
        {"received_from": aware, "received_to": aware},
        {"received_from": aware + timedelta(1), "received_to": aware},
        {"received_from": "2031-01-01T00:00:00Z"},
    ):
        with pytest.raises(ValueError):
            list_hl7_messages(**kwargs)


def test_extreme_dates_raise_value_error_not_overflow():
    with pytest.raises(ValueError):
        list_hl7_messages(received_from=datetime.min.replace(tzinfo=timezone(timedelta(hours=14))))
    with pytest.raises(ValueError):
        list_hl7_messages(received_to=datetime.max.replace(tzinfo=timezone(timedelta(hours=-14))))


def test_no_status_or_control_id_parameters():
    params = inspect.signature(list_hl7_messages).parameters
    assert "status" not in params and "message_control_id" not in params
    for name in ("status", "message_control_id"):
        with pytest.raises(TypeError):
            list_hl7_messages(**{name: "processed"})


def test_existing_functions_still_exported():
    assert callable(hl7_tracking.record_hl7_message)
    assert callable(hl7_tracking.get_processed_hl7_message)
