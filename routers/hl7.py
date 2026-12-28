"""HL7 v2 ADT message intake (A04 registration, A08 update) with optional HL7 ACK responses."""

import logging
import time
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

import intake_limits
import interface_credentials
import message_store
import metrics
from auth_dependencies import get_current_user, require_permission
from db_errors import RETRY_AFTER_SECONDS, retryable_unavailability
from event_order import StaleUpdate
from hl7_ack import generate_hl7_ack
from hl7_parser import HL7RejectionError, parse_hl7_message
from hl7_service import UnknownPatient, register_patient_from_hl7, update_patient_from_hl7
from hl7_tracking import list_hl7_messages
from identity_service import ReconciliationRequired, SourceNotAuthorized
from models import HL7InboundDetail, HL7InboundList, HL7MessageList

router = APIRouter()
ERROR_LOGGER = logging.getLogger("medibridge.errors")

CONTROL_ID_CONFLICT = "Message control ID was already used for a different message."


_ADT_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "text/plain": {"schema": {"type": "string", "description": "Raw HL7 ADT^A04 message"}}
        },
    }
}


def interface_principal(request: Request) -> dict:
    """The interface proven by its own credential. User tokens are not accepted here."""
    principal = interface_credentials.authenticate(request.headers.get("authorization"))
    if principal is None:
        metrics.credential_refused()
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing authentication credentials",
            headers={"WWW-Authenticate": interface_credentials.SCHEME},
        )
    return principal


@router.post(
    "/hl7/adt",
    tags=["HL7 Integration"],
    dependencies=[Depends(require_permission("patients:write"))],
    openapi_extra=_ADT_BODY,
)
async def receive_hl7_adt(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    return await _receive(request, current_user["id"])


@router.post("/hl7/interface/adt", tags=["HL7 Integration"], openapi_extra=_ADT_BODY)
async def receive_interface_hl7_adt(
    request: Request,
    principal: dict = Depends(interface_principal),
):
    result = await _receive(request, principal["user_id"], principal)
    # An interface has no business with internal record numbers.
    if isinstance(result, dict):
        result.pop("patient_id", None)
    return result


def _try_later(status_code: int, detail: str, wait: int, raw_message: str, request: Request):
    """A refusal the sender should retry: an application error, never an acceptance."""
    headers = {"Retry-After": str(wait)}
    if "application/hl7-v2" in request.headers.get("accept", "").lower():
        try:
            ack = generate_hl7_ack(
                parse_hl7_message(raw_message), acknowledgment_code="AE", error_message=detail
            )
        except ValueError:
            pass  # not a message that can be acknowledged
        else:
            return Response(
                content=ack,
                media_type="application/hl7-v2",
                status_code=status_code,
                headers=headers,
            )
    raise HTTPException(status_code=status_code, detail=detail, headers=headers)


async def _receive(request: Request, actor_id: int, credential: dict | None = None):
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()

    if content_type != "text/plain":
        raise HTTPException(status_code=415, detail="Content-Type must be text/plain.")

    body = await request.body()
    started = time.perf_counter()

    def counted(name: str) -> None:
        metrics.outcome(name, time.perf_counter() - started)

    # Passed on only when set, so an account submission calls the service as before.
    bound = {} if credential is None else {"credential": credential}
    route = "/hl7/adt" if credential is None else "/hl7/interface/adt"
    # Counted before anything is stored, an undecodable body included.
    wait = intake_limits.rate_refusal(actor_id)
    if wait:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        counted("rate_limited")
        return _try_later(429, "Too many messages from this sender.", wait, text, request)

    try:
        raw_message = body.decode("utf-8")
    except UnicodeDecodeError:
        # Replacing undecodable bytes would silently alter names and identifiers.
        message_store.record_outcome(None, actor_id, None, body, "rejected", "invalid_encoding")
        counted("invalid_encoding")
        raise HTTPException(status_code=400, detail="HL7 message must be valid UTF-8.") from None

    inbound_id = None

    def failed(status: str, error_code: str) -> None:
        message_store.record_outcome(inbound_id, actor_id, raw_message, body, status, error_code)
        counted(error_code)

    wants_hl7_ack = "application/hl7-v2" in request.headers.get("accept", "").lower()

    try:
        segments = parse_hl7_message(raw_message)
        message_type = segments["MSH"][0][8]
        # Committed before processing: if this fails, nothing is applied or claimed.
        inbound_id = message_store.receive(actor_id, raw_message, body)

        if message_type == "ADT^A04":
            result = register_patient_from_hl7(
                raw_message, actor_id=actor_id, inbound_id=inbound_id, **bound
            )

        elif message_type == "ADT^A08":
            result = update_patient_from_hl7(
                raw_message, actor_id=actor_id, inbound_id=inbound_id, **bound
            )

        else:
            raise ValueError("Unsupported HL7 message type.")

    except intake_limits.Backlogged as exc:
        counted("backlogged")
        wait = intake_limits.BACKLOG_RETRY_SECONDS
        return _try_later(503, str(exc), wait, raw_message, request)

    except ReconciliationRequired as exc:
        # Nothing was applied: the same message can be sent after reconciliation.
        failed("quarantined", "reconciliation_required")
        if wants_hl7_ack:
            ack = generate_hl7_ack(segments, acknowledgment_code="AE", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=409)
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    except StaleUpdate as exc:
        failed("quarantined", "stale_update")
        if wants_hl7_ack:
            ack = generate_hl7_ack(segments, acknowledgment_code="AE", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=409)
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    except SourceNotAuthorized as exc:
        failed("rejected", "source_not_authorized")
        if wants_hl7_ack:
            ack = generate_hl7_ack(segments, acknowledgment_code="AR", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=403)
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    except ValueError as exc:
        # A version rejection carries the parsed segments, so it is acknowledged with the
        # message's control ID like other validation rejections.
        if isinstance(exc, UnknownPatient):
            failed("rejected", "unknown_patient")
        elif isinstance(exc, HL7RejectionError):
            failed("rejected", "unsupported_profile")
        else:
            failed("rejected", "invalid_message")
        rejected = getattr(exc, "segments", None)
        if rejected is None and "segments" in locals():
            rejected = segments
        if wants_hl7_ack and rejected is not None:
            ack = generate_hl7_ack(rejected, acknowledgment_code="AR", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=400)

        raise HTTPException(status_code=400, detail=str(exc)) from exc

    except Exception as exc:
        unavailable = retryable_unavailability(exc) is not None
        # If the receipt itself could not be stored, a second try would only wait again.
        if unavailable and inbound_id is None:
            counted("database_unavailable")
        else:
            failed("failed", "database_unavailable" if unavailable else "processing_error")
        if wants_hl7_ack and "segments" in locals():
            status_code, headers = 500, None
            error_message = "Internal application processing error"
            # The sender may resend: say so as the JSON path does.
            reason = retryable_unavailability(exc)
            if reason is not None:
                ERROR_LOGGER.warning(
                    "database unavailable reason=%s method=POST route=%s", reason, route
                )
                status_code = 503
                headers = {"Retry-After": str(RETRY_AFTER_SECONDS[reason])}
                error_message = "Service temporarily unavailable"
            ack = generate_hl7_ack(segments, acknowledgment_code="AE", error_message=error_message)
            return Response(
                content=ack,
                media_type="application/hl7-v2",
                status_code=status_code,
                headers=headers,
            )

        raise

    counted(result["status"])
    if result["status"] == "conflict":
        if wants_hl7_ack:
            ack = generate_hl7_ack(
                segments, acknowledgment_code="AR", error_message=CONTROL_ID_CONFLICT
            )
            return Response(content=ack, media_type="application/hl7-v2", status_code=409)
        raise HTTPException(status_code=409, detail=CONTROL_ID_CONFLICT)

    if wants_hl7_ack:
        ack = generate_hl7_ack(segments, acknowledgment_code="AA")
        return Response(content=ack, media_type="application/hl7-v2")

    return result


@router.get(
    "/hl7/messages",
    tags=["HL7 Integration"],
    response_model=HL7MessageList,
    dependencies=[Depends(require_permission("integration:read"))],
)
def list_hl7_message_activity(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=9223372036854775807),
    sending_application: str | None = Query(default=None, min_length=1, max_length=100),
    sending_facility: str | None = Query(default=None, min_length=1, max_length=100),
    message_type: Literal["ADT^A04", "ADT^A08"] | None = None,
    received_from: datetime | None = None,
    received_to: datetime | None = None,
):
    """HL7 message activity (metadata only), newest first. Admin only."""
    try:
        return list_hl7_messages(
            limit=limit,
            offset=offset,
            sending_application=sending_application,
            sending_facility=sending_facility,
            message_type=message_type,
            received_from=received_from,
            received_to=received_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/hl7/inbound",
    tags=["HL7 Integration"],
    response_model=HL7InboundList,
    dependencies=[Depends(require_permission("integration:read"))],
)
def list_inbound_messages(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=9223372036854775807),
    status: Literal["received", "processed", "rejected", "quarantined", "failed"] | None = None,
):
    """Messages received, including refused ones, newest first (metadata only). Admin only."""
    items = message_store.list_messages(limit, offset, status)
    return {"limit": limit, "offset": offset, "items": items}


@router.get(
    "/hl7/inbound/{message_id}",
    tags=["HL7 Integration"],
    response_model=HL7InboundDetail,
    dependencies=[Depends(require_permission("integration:read"))],
)
def get_inbound_message(message_id: int):
    """One received message's control ID and delivery history. Admin only."""
    found = message_store.get_message(message_id) if 0 < message_id <= 2**63 - 1 else None
    if found is None:
        raise HTTPException(status_code=404, detail="Message not found.")
    return found
