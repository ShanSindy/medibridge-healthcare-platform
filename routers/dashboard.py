"""
Dashboard endpoints: aggregate counts and daily trends, never patient identifiers.

Both routes require dashboard:read. Which sections a caller sees is decided once per
request from permissions.get_allowed_roles; the service runs no SQL for a section the
caller cannot see and the section is absent from the response. Each request makes one
read-only database transaction and captures one `as_of` instant that every window uses.
"""

import re
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query

import dashboard_service
from auth_dependencies import require_permission
from db_engine import read_only_connection
from models import DashboardSummary, DashboardTrends
from permissions import get_allowed_roles

router = APIRouter()

# Section -> the permission that grants it.
SECTION_PERMISSIONS = {
    dashboard_service.PATIENTS_SECTION: "patients:read",
    dashboard_service.PROVIDERS_SECTION: "providers:read",
    dashboard_service.APPOINTMENTS_SECTION: "appointments:read",
    dashboard_service.HL7_SECTION: "integration:read",
}
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _visible_sections(role: str) -> frozenset[str]:
    return frozenset(
        section
        for section, permission in SECTION_PERMISSIONS.items()
        if role in get_allowed_roles(permission)
    )


def _parse_date(name: str, value: str | None) -> date | None:
    if value is None:
        return None
    if not _DATE.fullmatch(value):
        raise HTTPException(status_code=422, detail=f"'{name}' must be a date as YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(
            status_code=422, detail=f"'{name}' must be a valid calendar date"
        ) from None


@router.get(
    "/dashboard/summary",
    tags=["Dashboard"],
    response_model=DashboardSummary,
    response_model_exclude_unset=True,
)
def get_dashboard_summary(
    current_user: dict = Depends(require_permission("dashboard:read")),
):
    """Aggregate counts for the sections the caller may see."""

    as_of = _utc_now()
    visible = _visible_sections(current_user["role"])
    with read_only_connection() as conn:
        return dashboard_service.get_summary(conn, as_of, visible)


@router.get(
    "/dashboard/trends",
    tags=["Dashboard"],
    response_model=DashboardTrends,
    response_model_exclude_unset=True,
)
def get_dashboard_trends(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    current_user: dict = Depends(require_permission("dashboard:read")),
):
    """Zero-filled daily series over an inclusive UTC date window (at most 90 days)."""

    as_of = _utc_now()
    visible = _visible_sections(current_user["role"])
    try:
        from_date, to_date = dashboard_service.resolve_window(
            _parse_date("from", from_), _parse_date("to", to), as_of.date()
        )
    except dashboard_service.InvalidWindow as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    with read_only_connection() as conn:
        return dashboard_service.get_trends(conn, as_of, from_date, to_date, visible)
