"""Audit log retrieval for authorized administrators."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from audit_service import get_audit_logs
from auth_dependencies import require_permission
from models import AuditLogList

router = APIRouter()


@router.get("/audit-logs", response_model=AuditLogList)
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=9223372036854775807),
    action: str | None = Query(default=None, min_length=1, max_length=100),
    resource_type: str | None = Query(default=None, min_length=1, max_length=100),
    resource_id: str | None = Query(default=None, min_length=1, max_length=100),
    outcome: Literal["success", "failure"] | None = None,
    user_id: int | None = Query(default=None, ge=1, le=2147483647),
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    current_user: dict = Depends(require_permission("audit:read")),
):
    """Retrieve audit history for authorized administrators, optionally filtered."""

    filters = {
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "outcome": outcome,
        "user_id": user_id,
        "created_from": created_from,
        "created_to": created_to,
    }
    # Only filters that were supplied are passed on, so an unfiltered call is unchanged.
    supplied = {name: value for name, value in filters.items() if value is not None}

    try:
        items = get_audit_logs(limit=limit, offset=offset, **supplied)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"limit": limit, "offset": offset, "items": items}
