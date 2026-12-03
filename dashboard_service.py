"""
Dashboard aggregates: counts only, never patient identifiers.

Every function takes the request's connection (one read-only transaction, see
db_engine.read_only_connection) and the request's single `as_of` instant, and returns
plain Python data. Distributions are computed by SQL aggregation. A section's query
runs only when the caller may see that section (`visible`), so an unauthorized
section costs no SQL and is absent from the result.

READ COMMITTED: each statement sees the data committed when it starts, so sections
(and the series of one trends response) are not one snapshot of the database.
"""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Date, and_, cast, column, func, select, table
from sqlalchemy.engine import Connection

PATIENTS_SECTION = "patients"
PROVIDERS_SECTION = "providers"
APPOINTMENTS_SECTION = "appointments"
HL7_SECTION = "hl7"

GENDERS = ("male", "female", "other", "unknown")
APPOINTMENT_STATUSES = ("scheduled", "completed", "cancelled")
HL7_MESSAGE_TYPES = ("ADT^A04", "ADT^A08")
UPCOMING_HOURS = 168
MAX_TREND_DAYS = 90
DEFAULT_TREND_DAYS = 30

PATIENTS = table("patients", column("gender"), column("date_of_birth"))
PROVIDERS = table("providers", column("created_at"))
APPOINTMENTS = table("appointments", column("status"), column("starts_at"))
HL7_MESSAGES = table(
    "hl7_messages", column("message_type"), column("status"), column("received_at")
)


class InvalidWindow(ValueError):
    """The requested trends window is not allowed."""


def format_instant(value: datetime) -> str:
    """An aware instant as UTC with microseconds and an explicit Z suffix."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _plus(value: datetime, delta: timedelta) -> datetime:
    """value + delta, clamped to the latest representable instant rather than overflowing."""
    try:
        return value + delta
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)


def utc_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def _years_before(day: date, years: int) -> date:
    """
    The latest date of birth that has completed `years` years on `day`. A birthday on
    Feb 29 is reached on Mar 1 in non-leap years, so a Feb 29 `day` maps to Feb 28.
    """
    year = max(day.year - years, 1)
    try:
        return day.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def patients_summary(conn: Connection, as_of: datetime) -> dict:
    day = as_of.astimezone(UTC).date()
    born = PATIENTS.c.date_of_birth
    gender = PATIENTS.c.gender
    c18, c40, c65 = (_years_before(day, n) for n in (18, 40, 65))

    def count_where(condition):
        return func.count().filter(condition)

    row = conn.execute(
        select(
            func.count().label("total"),
            *(count_where(gender == g).label(g) for g in GENDERS),
            count_where(gender.not_in(GENDERS)).label("unrecognized"),
            count_where(and_(born <= day, born > c18)).label("a0"),
            count_where(and_(born <= c18, born > c40)).label("a18"),
            count_where(and_(born <= c40, born > c65)).label("a40"),
            count_where(born <= c65).label("a65"),
            count_where(born > day).label("invalid"),
        ).select_from(PATIENTS)
    ).one()
    return {
        "total": row.total,
        "by_gender": {**{g: getattr(row, g) for g in GENDERS}, "unrecognized": row.unrecognized},
        "age_bands": {
            "0-17": row.a0,
            "18-39": row.a18,
            "40-64": row.a40,
            "65+": row.a65,
            "invalid_dob": row.invalid,
        },
    }


def providers_summary(conn: Connection) -> dict:
    return {"total": conn.execute(select(func.count()).select_from(PROVIDERS)).scalar_one()}


def appointments_summary(conn: Connection, as_of: datetime) -> dict:
    today_start = utc_midnight(as_of.astimezone(UTC).date())
    today_end = _plus(today_start, timedelta(days=1))
    upcoming_end = _plus(as_of, timedelta(hours=UPCOMING_HOURS))
    status, starts = APPOINTMENTS.c.status, APPOINTMENTS.c.starts_at
    today = and_(starts >= today_start, starts < today_end)
    upcoming = and_(status == "scheduled", starts >= as_of, starts < upcoming_end)

    rows = conn.execute(
        select(
            status,
            func.count().label("n"),
            func.count().filter(today).label("today"),
            func.count().filter(upcoming).label("upcoming"),
        )
        .select_from(APPOINTMENTS)
        .group_by(status)
    ).all()
    by_status = dict.fromkeys(APPOINTMENT_STATUSES, 0)
    today_by_status = dict.fromkeys(APPOINTMENT_STATUSES, 0)
    upcoming_total = 0
    for row in rows:
        by_status[row.status] = row.n
        today_by_status[row.status] = row.today
        upcoming_total += row.upcoming
    return {
        "today": today_by_status,
        "upcoming_scheduled_7_days": upcoming_total,
        "by_status": by_status,
    }


def hl7_summary(conn: Connection, as_of: datetime) -> dict:
    today_start = utc_midnight(as_of.astimezone(UTC).date())
    today_end = _plus(today_start, timedelta(days=1))
    received = HL7_MESSAGES.c.received_at
    message_type = HL7_MESSAGES.c.message_type

    rows = conn.execute(
        select(
            message_type,
            func.count().label("n"),
            func.count().filter(and_(received >= today_start, received < today_end)).label("today"),
        )
        .select_from(HL7_MESSAGES)
        .where(HL7_MESSAGES.c.status == "processed")
        .group_by(message_type)
    ).all()
    by_type = dict.fromkeys((*HL7_MESSAGE_TYPES, "unrecognized"), 0)
    processed_today = 0
    for row in rows:
        key = row.message_type if row.message_type in HL7_MESSAGE_TYPES else "unrecognized"
        by_type[key] += row.n
        processed_today += row.today
    return {
        "processed_today": processed_today,
        "processed_total": sum(by_type.values()),
        "by_message_type": by_type,
    }


def get_summary(conn: Connection, as_of: datetime, visible: frozenset[str]) -> dict:
    """The summary document; only visible sections are queried and present."""
    result: dict = {"as_of": format_instant(as_of)}
    if PATIENTS_SECTION in visible:
        result["patients"] = patients_summary(conn, as_of)
    if PROVIDERS_SECTION in visible:
        result["providers"] = providers_summary(conn)
    if APPOINTMENTS_SECTION in visible:
        result["appointments"] = appointments_summary(conn, as_of)
    if HL7_SECTION in visible:
        result["hl7"] = hl7_summary(conn, as_of)
    return result


def resolve_window(from_date: date | None, to_date: date | None, today: date) -> tuple[date, date]:
    """
    Validate and default the trends window (inclusive UTC dates). Raises InvalidWindow.
    Nothing is added to a date before `to_date <= today` is known, so no calendar
    extreme can overflow.
    """
    if (from_date is None) != (to_date is None):
        raise InvalidWindow("'from' and 'to' must be given together")
    if to_date is None:
        to_date = today
        from_date = today - timedelta(days=DEFAULT_TREND_DAYS - 1)
    if from_date > to_date:
        raise InvalidWindow("'from' must not be after 'to'")
    if to_date > today:
        raise InvalidWindow("'to' must not be in the future")
    if (to_date - from_date).days + 1 > MAX_TREND_DAYS:
        raise InvalidWindow(f"The window must not exceed {MAX_TREND_DAYS} days")
    return from_date, to_date


def _utc_day(value):
    return cast(func.timezone("UTC", value), Date)


def _in_window(value, start: datetime, end: datetime):
    return and_(value >= start, value < end)


def get_trends(
    conn: Connection,
    as_of: datetime,
    from_date: date,
    to_date: date,
    visible: frozenset[str],
) -> dict:
    """Zero-filled daily series for a window already validated by resolve_window."""
    start = utc_midnight(from_date)
    end = _plus(utc_midnight(to_date), timedelta(days=1))  # to_date <= today
    days = [from_date + timedelta(days=i) for i in range((to_date - from_date).days + 1)]
    result: dict = {
        "as_of": format_instant(as_of),
        "window": {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
            "days": len(days),
            "timezone": "UTC",
        },
    }
    if APPOINTMENTS_SECTION in visible:
        result["appointments"] = {"series": appointment_series(conn, days, start, end)}
    if PROVIDERS_SECTION in visible:
        result["providers"] = {"series": provider_series(conn, days, start, end)}
    if HL7_SECTION in visible:
        result["hl7"] = {"series": hl7_series(conn, days, start, end)}
    return result


def appointment_series(conn: Connection, days: list[date], start, end) -> list[dict]:
    day = _utc_day(APPOINTMENTS.c.starts_at).label("day")
    rows = conn.execute(
        select(day, APPOINTMENTS.c.status, func.count().label("n"))
        .where(_in_window(APPOINTMENTS.c.starts_at, start, end))
        .group_by(day, APPOINTMENTS.c.status)
    ).all()
    counts = {d: dict.fromkeys(APPOINTMENT_STATUSES, 0) for d in days}
    for row in rows:
        counts[row.day][row.status] = row.n
    return [{"date": d.isoformat(), **counts[d]} for d in days]


def provider_series(conn: Connection, days: list[date], start, end) -> list[dict]:
    day = _utc_day(PROVIDERS.c.created_at).label("day")
    rows = conn.execute(
        select(day, func.count().label("n"))
        .where(_in_window(PROVIDERS.c.created_at, start, end))
        .group_by(day)
    ).all()
    counts = {row.day: row.n for row in rows}
    return [{"date": d.isoformat(), "created": counts.get(d, 0)} for d in days]


def hl7_series(conn: Connection, days: list[date], start, end) -> list[dict]:
    day = _utc_day(HL7_MESSAGES.c.received_at).label("day")
    rows = conn.execute(
        select(day, func.count().label("n"))
        .where(HL7_MESSAGES.c.status == "processed")
        .where(_in_window(HL7_MESSAGES.c.received_at, start, end))
        .group_by(day)
    ).all()
    counts = {row.day: row.n for row in rows}
    return [{"date": d.isoformat(), "processed": counts.get(d, 0)} for d in days]
