from datetime import UTC, datetime

from sqlalchemy import text

from db_engine import read_only_connection

# The pre-Phase 2 query, with named bind parameters in place of %s placeholders.
AUDIT_LOG_PAGE = text(
    """
    SELECT
        id,
        user_id,
        action,
        resource_type,
        resource_id,
        outcome,
        created_at
    FROM audit_logs
    ORDER BY created_at DESC, id DESC
    LIMIT :limit OFFSET :offset
    """
)


_MAX_TEXT = 100
_MAX_USER_ID = 2147483647

# Fixed SQL fragments only; filter values are always bound parameters.
_AUDIT_LOG_SELECT = """
    SELECT
        id,
        user_id,
        action,
        resource_type,
        resource_id,
        outcome,
        created_at
    FROM audit_logs
"""
_AUDIT_LOG_ORDER = " ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"


def _text_filter(name: str, value) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= _MAX_TEXT:
        raise ValueError(f"{name} must be a string of 1 to {_MAX_TEXT} characters")
    return value


def _utc(name: str, value) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError(f"{name} is out of range") from None


def get_audit_logs(
    limit: int = 50,
    offset: int = 0,
    *,
    action: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    outcome: str | None = None,
    user_id: int | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> list[dict]:
    """
    Retrieve paginated audit event metadata, optionally filtered.

    All filters are optional, exact-match and AND-combined; created_from/created_to
    bound created_at as the half-open interval [created_from, created_to). Invalid
    filter values raise ValueError. The details column is never returned.

    Runs through db_engine.read_only_connection(): a pooled connection in a transaction
    that PostgreSQL keeps read-only, with the engine's statement and lock timeouts, rolled
    back when the block ends. Database errors propagate as SQLAlchemy `DBAPIError`
    subclasses, with the original psycopg error in `.orig`.
    """

    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")

    if offset < 0:
        raise ValueError("offset must be non-negative")

    conditions = []
    params: dict = {"limit": limit, "offset": offset}

    for name, value in (
        ("action", action),
        ("resource_type", resource_type),
        ("resource_id", resource_id),
    ):
        if value is not None:
            params[name] = _text_filter(name, value)
            conditions.append(f"{name} = :{name}")

    if outcome is not None:
        if outcome not in ("success", "failure"):
            raise ValueError("outcome must be 'success' or 'failure'")
        params["outcome"] = outcome
        conditions.append("outcome = :outcome")

    if user_id is not None:
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            raise ValueError("user_id must be an integer")
        if not 1 <= user_id <= _MAX_USER_ID:
            raise ValueError(f"user_id must be between 1 and {_MAX_USER_ID}")
        params["user_id"] = user_id
        conditions.append("user_id = :user_id")

    start = _utc("created_from", created_from) if created_from is not None else None
    end = _utc("created_to", created_to) if created_to is not None else None
    if start is not None and end is not None and start >= end:
        raise ValueError("created_from must be earlier than created_to")
    if start is not None:
        params["created_from"] = start
        conditions.append("created_at >= :created_from")
    if end is not None:
        params["created_to"] = end
        conditions.append("created_at < :created_to")

    if conditions:
        query = text(_AUDIT_LOG_SELECT + " WHERE " + " AND ".join(conditions) + _AUDIT_LOG_ORDER)
    else:
        query = AUDIT_LOG_PAGE

    with read_only_connection() as conn:
        rows = conn.execute(query, params).mappings()
        return [dict(row) for row in rows]
