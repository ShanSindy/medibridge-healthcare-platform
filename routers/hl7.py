"""HL7 v2 ADT message intake (A04 registration, A08 update) with optional HL7 ACK responses."""

import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from auth_dependencies import get_current_user, require_permission
from db_errors import RETRY_AFTER_SECONDS, retryable_unavailability
from hl7_ack import generate_hl7_ack
from hl7_parser import parse_hl7_message
from hl7_service import register_patient_from_hl7, update_patient_from_hl7
from hl7_tracking import list_hl7_messages
from identity_service import ReconciliationRequired, SourceNotAuthorized
from models import HL7MessageList

router = APIRouter()
ERROR_LOGGER = logging.getLogger("medibridge.errors")

CONTROL_ID_CONFLICT = "Message control ID was already used for a different message."


@router.post(
    "/hl7/adt",
    tags=["HL7 Integration"],
    dependencies=[Depends(require_permission("patients:write"))],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "text/plain": {
                    "schema": {"type": "string", "description": "Raw HL7 ADT^A04 message"}
                }
            },
        }
    },
)
async def receive_hl7_adt(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()

    if content_type != "text/plain":
        raise HTTPException(status_code=415, detail="Content-Type must be text/plain.")

    try:
        raw_message = (await request.body()).decode("utf-8")
    except UnicodeDecodeError:
        # Replacing undecodable bytes would silently alter names and identifiers.
        raise HTTPException(status_code=400, detail="HL7 message must be valid UTF-8.") from None

    wants_hl7_ack = "application/hl7-v2" in request.headers.get("accept", "").lower()

    try:
        segments = parse_hl7_message(raw_message)
        message_type = segments["MSH"][0][8]

        if message_type == "ADT^A04":
            result = register_patient_from_hl7(raw_message, actor_id=current_user["id"])

        elif message_type == "ADT^A08":
            result = update_patient_from_hl7(raw_message, actor_id=current_user["id"])

        else:
            raise ValueError("Unsupported HL7 message type.")

    except ReconciliationRequired as exc:
        # Nothing was recorded or changed: the same message can be sent after reconciliation.
        if wants_hl7_ack:
            ack = generate_hl7_ack(segments, acknowledgment_code="AE", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=409)
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    except SourceNotAuthorized as exc:
        if wants_hl7_ack:
            ack = generate_hl7_ack(segments, acknowledgment_code="AR", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=403)
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    except ValueError as exc:
        # A version rejection carries the parsed segments, so it is acknowledged with the
        # message's control ID like other validation rejections.
        rejected = getattr(exc, "segments", None)
        if rejected is None and "segments" in locals():
            rejected = segments
        if wants_hl7_ack and rejected is not None:
            ack = generate_hl7_ack(rejected, acknowledgment_code="AR", error_message=str(exc))
            return Response(content=ack, media_type="application/hl7-v2", status_code=400)

        raise HTTPException(status_code=400, detail=str(exc)) from exc

    except Exception as exc:
        if wants_hl7_ack and "segments" in locals():
            status_code, headers = 500, None
            error_message = "Internal application processing error"
            # Nothing was committed and the sender may resend: say so as the JSON path does.
            reason = retryable_unavailability(exc)
            if reason is not None:
                ERROR_LOGGER.warning(
                    "database unavailable reason=%s method=POST route=/hl7/adt", reason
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
