"""Reconciliation of patient identifiers, for authorized administrators."""

from fastapi import APIRouter, Depends, HTTPException, Query

from auth_dependencies import require_permission
from identity_service import (
    ReconciliationRefused,
    list_namespaces,
    list_reconciliations,
    list_unscoped_identifiers,
    reconcile_identifier,
)
from models import (
    IdentifierNamespaceList,
    ReconciliationList,
    ReconciliationRecord,
    ReconciliationRequest,
    UnscopedIdentifierList,
)

router = APIRouter()

_TAGS = ["Patient identity"]

_MANAGE = require_permission("identity:manage")


@router.get("/identity/namespaces", tags=_TAGS, response_model=IdentifierNamespaceList)
def namespaces(current_user: dict = Depends(_MANAGE)):
    return {"items": list_namespaces()}


@router.get("/identity/unscoped-identifiers", tags=_TAGS, response_model=UnscopedIdentifierList)
def unscoped_identifiers(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=9223372036854775807),
    value: str | None = Query(default=None, min_length=1, max_length=100),
    current_user: dict = Depends(_MANAGE),
):
    """Identifiers that no namespace has been assigned to."""
    if value is not None and not value.isprintable():
        raise HTTPException(status_code=422, detail="Control characters are not accepted.")
    items = list_unscoped_identifiers(limit, offset, value)
    return {"limit": limit, "offset": offset, "items": items}


@router.get("/identity/reconciliations", tags=_TAGS, response_model=ReconciliationList)
def reconciliations(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=9223372036854775807),
    current_user: dict = Depends(_MANAGE),
):
    """The history of identifiers moved between systems, newest first."""
    return {"limit": limit, "offset": offset, "items": list_reconciliations(limit, offset)}


@router.post(
    "/identity/identifiers/{identifier_id}/reconcile",
    tags=_TAGS,
    response_model=ReconciliationRecord,
)
def reconcile(
    identifier_id: int,
    request: ReconciliationRequest,
    current_user: dict = Depends(_MANAGE),
):
    """Move one identifier into a namespace, recording the actor and the reason."""
    if not 1 <= identifier_id <= 2147483647:
        raise HTTPException(status_code=404, detail="Identifier not found.")
    try:
        return reconcile_identifier(
            identifier_id,
            namespace=request.namespace,
            expected_system=request.expected_system,
            expected_value=request.expected_value,
            value=request.value,
            reason=request.reason,
            actor_id=current_user["id"],
        )
    except ReconciliationRefused as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
