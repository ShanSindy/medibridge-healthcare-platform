"""Service information, liveness and readiness endpoints."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import readiness

router = APIRouter()


@router.get("/")
def home():
    return {"application": "MediBridge", "status": "running"}


@router.get("/health")
def health_check():
    return {"status": "healthy", "service": "MediBridge API"}


@router.get(
    "/ready",
    responses={503: {"description": "The database check failed or timed out."}},
)
def readiness_check():
    """
    Readiness, separate from liveness: 200 when a read-only database round trip succeeds within
    the deadline, otherwise 503. Fixed bodies, no credentials, nothing written.
    """
    if readiness.is_ready():
        return {"status": "ready"}
    return JSONResponse(status_code=503, content={"status": "unavailable"})
