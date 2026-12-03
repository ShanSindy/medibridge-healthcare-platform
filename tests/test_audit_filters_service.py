# ruff: noqa: PT011  (ValueError is the contract; messages are not part of it)
"""
audit_service.get_audit_logs: unfiltered compatibility and the optional filters, against
this session's disposable database with synthetic rows inserted directly.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from audit_service import get_audit_logs
from tests.pg_helpers import verified_connection

FIELDS = ["id", "user_id", "action", "resource_type", "resource_id", "outcome", "created_at"]
T0 = datetime(2031, 5, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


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
        "details, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (user_id, action, resource_type, resource_id, outcome, details, created_at),
    ).fetchone()[0]


def make_user(conn, n) -> int:
    return conn.execute(
        "INSERT INTO users (username, email, password_hash, role) "
        "VALUES (%s, %s, 'x', 'admin') RETURNING id",
        (f"synthetic-audit-user-{n}", f"synthetic-audit-{n}@example.invalid"),
    ).fetchone()[0]


def ids(rows):
    return [row["id"] for row in rows]


def count(conn) -> int:
    return conn.execute("SELECT count(*) FROM audit_logs").fetchone()[0]


# --- Unfiltered behaviour (characterized against the pre-filter implementation) ---


def test_unfiltered_order_fields_and_paging(direct):
    a = add(direct, T0)
    b = add(direct, T0 + timedelta(hours=1))
    c = add(direct, T0 + timedelta(hours=1))
    rows = get_audit_logs()
    assert ids(rows) == [c, b, a]
    assert all(list(row) == FIELDS for row in rows)
    assert ids(get_audit_logs(2, 0)) == [c, b]
    assert ids(get_audit_logs(2, 2)) == [a]
    assert ids(get_audit_logs(limit=1, offset=1)) == [b]


def test_unfiltered_empty(direct):
    assert get_audit_logs() == []


def test_unfiltered_details_never_returned(direct):
    add(direct, details='{"k": "v"}')
    assert all("details" not in row for row in get_audit_logs())


@pytest.mark.parametrize("limit", [0, -1, 101])
def test_unfiltered_limit_validation(limit):
    with pytest.raises(ValueError, match="limit must be between 1 and 100"):
        get_audit_logs(limit=limit)


def test_unfiltered_offset_validation():
    with pytest.raises(ValueError, match="offset must be non-negative"):
        get_audit_logs(offset=-1)
    assert get_audit_logs(limit=100, offset=0) == []


# --- Filters ---


def test_each_filter_alone(direct):
    user = make_user(direct, 1)
    target = add(
        direct,
        T0,
        action="a.target",
        resource_type="rt.target",
        resource_id="rid-target",
        outcome="failure",
        user_id=user,
    )
    other = add(direct, T0 + timedelta(hours=1))
    assert ids(get_audit_logs(action="a.target")) == [target]
    assert ids(get_audit_logs(resource_type="rt.target")) == [target]
    assert ids(get_audit_logs(resource_id="rid-target")) == [target]
    assert ids(get_audit_logs(outcome="failure")) == [target]
    assert ids(get_audit_logs(outcome="success")) == [other]
    assert ids(get_audit_logs(user_id=user)) == [target]
    assert ids(get_audit_logs(created_from=T0 + timedelta(minutes=1))) == [other]
    assert ids(get_audit_logs(created_to=T0 + timedelta(minutes=1))) == [target]


def test_exact_match_is_case_sensitive_and_not_partial(direct):
    add(direct, action="Patient.Read")
    assert get_audit_logs(action="patient.read") == []
    assert get_audit_logs(action="Patient") == []
    assert len(get_audit_logs(action="Patient.Read")) == 1


def test_filters_are_and_combined(direct):
    user = make_user(direct, 1)
    hit = add(direct, T0, action="x", resource_type="y", resource_id="z", user_id=user)
    add(direct, T0, action="x", resource_type="y", resource_id="other", user_id=user)
    add(direct, T0, action="x", resource_type="y", resource_id="z", outcome="failure")
    add(direct, T0 + timedelta(days=1), action="x", resource_type="y", resource_id="z")
    rows = get_audit_logs(
        action="x",
        resource_type="y",
        resource_id="z",
        outcome="success",
        user_id=user,
        created_from=T0,
        created_to=T0 + timedelta(hours=1),
    )
    assert ids(rows) == [hit]
    assert all(list(row) == FIELDS for row in rows)


def test_filtered_pagination_is_stable_with_equal_created_at(direct):
    made = [add(direct, T0, action="p") for _ in range(5)]
    add(direct, T0, action="q")
    expected = list(reversed(made))
    pages = [ids(get_audit_logs(2, off, action="p")) for off in (0, 2, 4)]
    assert pages == [expected[0:2], expected[2:4], expected[4:5]]
    assert get_audit_logs(2, 6, action="p") == []


def test_empty_results(direct):
    add(direct)
    assert get_audit_logs(action="nothing") == []
    assert get_audit_logs(resource_id="nothing") == []
    assert get_audit_logs(user_id=2147483647) == []


def test_half_open_time_boundaries(direct):
    lo = add(direct, T0)
    mid = add(direct, T0 + timedelta(hours=1))
    hi = add(direct, T0 + timedelta(hours=2))
    rows = get_audit_logs(created_from=T0, created_to=T0 + timedelta(hours=2))
    assert ids(rows) == [mid, lo]  # from inclusive, to exclusive
    assert hi not in ids(rows)
    # Non-UTC offsets are converted: same instant as T0.
    plus3 = timezone(timedelta(hours=3))
    assert ids(get_audit_logs(created_from=T0.astimezone(plus3), created_to=T0 + timedelta(1))) == [
        hi,
        mid,
        lo,
    ]


def test_time_bounds_validation():
    naive = datetime(2031, 1, 1)
    aware = datetime(2031, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        get_audit_logs(created_from=naive)
    with pytest.raises(ValueError):
        get_audit_logs(created_to=naive)
    with pytest.raises(ValueError):
        get_audit_logs(created_from=aware, created_to=aware)
    with pytest.raises(ValueError):
        get_audit_logs(created_from=aware + timedelta(1), created_to=aware)


def test_extreme_dates_raise_value_error_not_overflow():
    far_west = timezone(timedelta(hours=-14))
    far_east = timezone(timedelta(hours=14))
    with pytest.raises(ValueError):
        get_audit_logs(created_from=datetime.min.replace(tzinfo=far_east))
    with pytest.raises(ValueError):
        get_audit_logs(created_to=datetime.max.replace(tzinfo=far_west))


@pytest.mark.parametrize("user_id", [0, -1, 2147483648, True, False, "1", 1.0])
def test_user_id_rejected(user_id):
    with pytest.raises(ValueError):
        get_audit_logs(user_id=user_id)


@pytest.mark.parametrize("user_id", [1, 2147483647])
def test_user_id_bounds_accepted(direct, user_id):
    assert get_audit_logs(user_id=user_id) == []


@pytest.mark.parametrize("name", ["action", "resource_type", "resource_id"])
def test_text_filter_length_and_emptiness(direct, name):
    for bad in ("", "a" * 101, 5):
        with pytest.raises(ValueError):
            get_audit_logs(**{name: bad})
    assert get_audit_logs(**{name: "a" * 100}) == []
    assert get_audit_logs(**{name: " "}) == []  # no trimming; a space is a valid value


@pytest.mark.parametrize("outcome", ["", "SUCCESS", "ok", " success", 1])
def test_outcome_rejected(outcome):
    with pytest.raises(ValueError):
        get_audit_logs(outcome=outcome)


@pytest.mark.parametrize("name", ["action", "resource_type", "resource_id"])
@pytest.mark.parametrize(
    "payload", ["x' OR '1'='1", "x'; DROP TABLE audit_logs; --", "%", "_", "x\\' OR 1=1 --"]
)
def test_injection_style_strings_are_literal_and_inert(direct, name, payload):
    add(direct)
    add(direct, action="a.two")
    before = count(direct)
    assert get_audit_logs(**{name: payload}) == []
    assert count(direct) == before
    # A row holding the payload verbatim is matched literally.
    hit = add(direct, **{name: payload})
    assert ids(get_audit_logs(**{name: payload})) == [hit]


def test_response_fields_exact(direct):
    add(direct, details='{"secret": 1}')
    (row,) = get_audit_logs(action="a.one")
    assert list(row) == FIELDS
