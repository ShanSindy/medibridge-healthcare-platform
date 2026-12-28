"""Metrics for a scraper on the internal network. Off unless METRICS_ENABLED is set."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

import metrics

router = APIRouter()


@router.get("/metrics", response_class=PlainTextResponse)
def metrics_text():
    if not metrics.enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")
