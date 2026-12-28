"""
MediBridge API entry point (`main:app`).

Creates the FastAPI application, registers the FHIR-aware request
validation error handler, and includes the API routers. Route handlers
live in the routers package.

The lifespan does nothing at startup: no database connection, engine,
migration or seeding. At shutdown it closes the shared database engine's
idle connections, if the engine was ever created (see db_engine.py).
"""

import asyncio
import logging
import os
import re
import sys
import time
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import exc as sa_exc
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import db_engine
from db_errors import RETRY_AFTER_SECONDS, retryable_unavailability, sqlstate
from fhir import create_operation_outcome
from http_policy import http_policy_origins, wrap_with_http_policy
from rate_limit import RateLimitMiddleware, rate_limiter_from_environ
from request_limits import RequestBodyLimitMiddleware
from routers import (
    appointments,
    audit_logs,
    auth,
    dashboard,
    hl7,
    identity,
    patients,
    providers,
    system,
)
from routers import fhir as fhir_routes
from routers import metrics as metrics_routes
from runtime_config import validate_runtime_configuration

# Unexpected-error diagnostics. Exception text is never logged: database DETAIL and chained
# causes can hold patient or account values. Only the fixed fields below are written.
ERROR_LOGGER = logging.getLogger("medibridge.errors")
ACCESS_LOGGER = logging.getLogger("medibridge.access")
ACCESS_HANDLER_NAME = "medibridge-access-stdout"


class _DropUvicornAccessRecords(logging.Filter):
    """Uvicorn's access records carry the raw request target and the client address. They
    are dropped here; `medibridge.access` writes the sanitized replacement. Uvicorn writes
    access records only through `uvicorn.access`, so nothing else is affected."""

    def filter(self, record: logging.LogRecord) -> bool:
        return False


def _configure_access_logging() -> None:
    # A filter is not removed by logging.config.dictConfig (it only removes handlers), so
    # this holds whichever of Uvicorn's configuration or this import happens first.
    uvicorn_access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _DropUvicornAccessRecords) for f in uvicorn_access.filters):
        uvicorn_access.addFilter(_DropUvicornAccessRecords())
    if not any(h.name == ACCESS_HANDLER_NAME for h in ACCESS_LOGGER.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.name = ACCESS_HANDLER_NAME
        handler.setFormatter(logging.Formatter("%(message)s"))
        ACCESS_LOGGER.addHandler(handler)
        ACCESS_LOGGER.setLevel(logging.INFO)
        ACCESS_LOGGER.propagate = False


_configure_access_logging()
PROJECT_ROOT = Path(__file__).resolve().parent
ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
SQLSTATE_PATTERN = re.compile(r"[0-9A-Z]{5}")
NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,80}")
UNMATCHED_ROUTE = "<unmatched>"
MAX_FRAMES = 3


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        # Uvicorn runs this after it stops accepting connections and has waited for open
        # requests. It does not run at all on a forced exit (a second Ctrl+C), and work
        # in threadpool threads can outlive a graceful-shutdown timeout; connections left
        # in those cases end with the process. Never creates an engine; a no-op if no
        # request used one.
        db_engine.dispose_engine()


def route_template(scope: Scope) -> str:
    """The code template of the matched route (FastAPI records it in the scope), or a fixed
    label. The raw path is never used: it can carry patient or control identifiers."""
    template = getattr(scope.get("route"), "path", None)
    return template if isinstance(template, str) else UNMATCHED_ROUTE


def _classify(exc: BaseException) -> tuple[str, str]:
    """A fixed category and a validated SQLSTATE ('-' when none)."""
    if isinstance(exc, (psycopg.Error, sa_exc.DBAPIError)):
        state = sqlstate(exc) or ""
        return "database_error", state if SQLSTATE_PATTERN.fullmatch(state) else "-"
    if isinstance(exc, sa_exc.SQLAlchemyError):
        return "sqlalchemy_error", "-"
    return "unexpected_error", "-"


def _frame_label(frame: traceback.FrameSummary) -> str:
    """`module-relative file:line:function`. No source text and no frame locals."""
    try:
        location = Path(frame.filename).resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError, OSError:
        location = "<external>"
    name = frame.name if NAME_PATTERN.fullmatch(frame.name) else "?"
    return f"{location}:{frame.lineno}:{name}"


class UnexpectedErrorBoundary:
    """
    Outermost ASGI layer for HTTP requests. It does two things:

    1. Unexpected errors: Starlette's ServerErrorMiddleware sends the generic 500 and then
       re-raises, and Uvicorn logs a re-raised exception with its full text. This layer logs
       one fixed line instead and does not re-raise.
    2. Access events: one fixed line per request on `medibridge.access`. Status and
       completion are recorded only after the underlying send returns normally, so a send
       that raises is never reported as forwarded. A passive receive wrapper observes
       `http.disconnect` when the application itself reads `receive`; every message is
       forwarded unchanged and no task is started. Bodies are not buffered.

    Cancellation and other BaseException subclasses are not caught.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started_at = time.monotonic()
        response = {"status": None, "complete": False, "disconnected_early": False}

        async def tracked_receive() -> Message:
            message = await receive()
            if message["type"] == "http.disconnect" and not response["complete"]:
                response["disconnected_early"] = True
            return message

        async def tracked_send(message: Message) -> None:
            # Record only after the underlying send returns: a send that raises was not
            # forwarded, so it must not be reported as a sent status or a completed body.
            await send(message)
            if message["type"] == "http.response.start":
                response["status"] = message["status"]
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                response["complete"] = True

        outcome = "incomplete"
        try:
            await self.app(scope, tracked_receive, tracked_send)
            # A disconnect seen before the final body makes the return incomplete, even if a
            # later send was silently discarded. A disconnect after completion changes nothing.
            completed = response["complete"] and not response["disconnected_early"]
            outcome = "completed" if completed else "incomplete"
        except Exception as exc:
            outcome = "error"
            category, state = _classify(exc)
            method = scope["method"] if scope["method"] in ALLOWED_METHODS else "OTHER"
            frames = [
                _frame_label(f) for f in traceback.extract_tb(exc.__traceback__)[-MAX_FRAMES:]
            ]
            ERROR_LOGGER.error(
                "unexpected application error category=%s sqlstate=%s method=%s route=%s frames=%s",
                category,
                state,
                method,
                route_template(scope),
                " > ".join(frames) or "-",
            )
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            _log_access(scope, response, outcome, started_at)


def _log_access(scope: Scope, response: dict, outcome: str, started_at: float) -> None:
    method = scope["method"] if scope["method"] in ALLOWED_METHODS else "OTHER"
    status = response["status"] if response["status"] is not None else "-"
    duration_ms = int((time.monotonic() - started_at) * 1000)
    ACCESS_LOGGER.info(
        "access method=%s route=%s status=%s outcome=%s response_complete=%s duration_ms=%d",
        method,
        route_template(scope),
        status,
        outcome,
        "yes" if response["complete"] else "no",
        duration_ms,
    )


# The non-FHIR 422 entry: exactly loc, msg and type (no input or ctx).
SAFE_VALIDATION_ERROR_SCHEMA = {
    "title": "ValidationError",
    "type": "object",
    "properties": {
        "loc": {"type": "array", "items": {"type": "string"}},
        "msg": {"type": "string"},
        "type": {"type": "string"},
    },
    "required": ["loc", "msg", "type"],
}


class SafeFastAPI(FastAPI):
    """FastAPI with the unexpected-error boundary outside Starlette's error middleware.
    The stack is built by the app, so uvicorn and TestClient both use it."""

    def build_middleware_stack(self) -> ASGIApp:
        # Inside the boundary: security headers, then CORS for the configured origins, then the
        # rate limit, then the request body limit, then Starlette's error middleware. A 500 from an
        # allowed origin keeps the CORS headers and the sanitized body; the access event and the
        # sanitized response are unchanged. The body limit's 400 and 413 and the rate limit's 429
        # carry the same headers. A request refused by the rate limit reads no body.
        return UnexpectedErrorBoundary(
            wrap_with_http_policy(
                RateLimitMiddleware(
                    RequestBodyLimitMiddleware(super().build_middleware_stack()), RATE_LIMITER
                ),
                HTTP_POLICY_ORIGINS,
            )
        )

    def openapi(self) -> dict:
        # Applied on every call: FastAPI regenerates the schema when the routes change, which
        # drops any earlier edit. Only the ValidationError component is replaced.
        schema = super().openapi()
        schemas = schema.get("components", {}).get("schemas", {})
        if "ValidationError" in schemas:
            schemas["ValidationError"] = SAFE_VALIDATION_ERROR_SCHEMA
        return schema


validate_runtime_configuration(os.environ)  # fail closed before any configuration is used
HTTP_POLICY_ORIGINS = http_policy_origins(os.environ)
RATE_LIMITER = rate_limiter_from_environ(os.environ)
app = SafeFastAPI(lifespan=lifespan)


# Non-FHIR 422 responses carry only loc, msg and type. Messages come from this fixed map,
# keyed by Pydantic's error type; every other type gets the generic fallback. Messages are
# never taken from the error, so custom validator text and submitted values never appear.
VALIDATION_MESSAGES = {
    "missing": "Field required",
    "int_parsing": "Input should be a valid integer",
    "int_type": "Input should be a valid integer",
    "float_parsing": "Input should be a valid number",
    "float_type": "Input should be a valid number",
    "bool_parsing": "Input should be a valid boolean",
    "bool_type": "Input should be a valid boolean",
    "date_parsing": "Input should be a valid date",
    "date_type": "Input should be a valid date",
    "datetime_parsing": "Input should be a valid datetime",
    "datetime_type": "Input should be a valid datetime",
    "string_type": "Input should be a valid string",
    "string_too_short": "String is too short",
    "string_too_long": "String is too long",
    "string_pattern_mismatch": "String does not match the required format",
    "literal_error": "Input is not an allowed value",
    "enum": "Input is not an allowed value",
    "extra_forbidden": "Extra field is not allowed",
    "json_invalid": "Malformed JSON",
    "json_type": "Input should be a JSON object",
    "list_type": "Input should be a valid list",
    "dict_type": "Input should be a valid object",
    "value_error": "Invalid value",
    "assertion_error": "Invalid value",
}
FALLBACK_VALIDATION_TYPE = "value_error"
FALLBACK_VALIDATION_MESSAGE = "Invalid value"
MAX_VALIDATION_ERRORS = 20
SAFE_LOCATION_CATEGORIES = frozenset({"body", "query", "path"})
UNTRUSTED_LOCATION = "?"


def _trusted_location_names(route) -> dict[str, set[str]]:
    """Names the matched route declares at the first location level. Nothing deeper is trusted.

    A single body model's fields are trusted. A single non-model body (for example a dict)
    has no trusted first-level names, because its keys come from the client. With several
    body parameters, the declared parameter names are trusted.
    """
    names = {"body": set(), "query": set(), "path": set()}
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return names
    body = list(dependant.body_params)
    if len(body) == 1:
        model = body[0].field_info.annotation
        if isinstance(model, type) and issubclass(model, BaseModel):
            for field_name, field in model.model_fields.items():
                names["body"].add(field_name)
                if field.alias:
                    names["body"].add(field.alias)
    else:
        names["body"].update(param.name for param in body)
    for param in dependant.query_params:
        names["query"].update(filter(None, (param.name, param.alias)))
    for param in dependant.path_params:
        names["path"].update(filter(None, (param.name, param.alias)))
    return names


def _safe_location(loc, names: dict[str, set[str]], error_type: str) -> list[str]:
    """At most three components: category, then one trusted name. Everything else is '?'."""
    items = list(loc)[:3]
    if not items or not isinstance(items[0], str) or items[0] not in SAFE_LOCATION_CATEGORIES:
        return [UNTRUSTED_LOCATION]
    category = items[0]
    result = [category]
    if len(items) > 1:
        component = items[1]
        trusted = (
            isinstance(component, str)
            and error_type != "extra_forbidden"
            and component in names[category]
        )
        result.append(component if trusted else UNTRUSTED_LOCATION)
    if len(items) > 2:
        result.append(UNTRUSTED_LOCATION)
    return result


def safe_validation_detail(errors: list[dict], route) -> list[dict]:
    names = _trusted_location_names(route)
    detail = []
    for error in errors[:MAX_VALIDATION_ERRORS]:
        error_type = error.get("type", "")
        if error_type in VALIDATION_MESSAGES:
            safe_type, message = error_type, VALIDATION_MESSAGES[error_type]
        else:
            safe_type, message = FALLBACK_VALIDATION_TYPE, FALLBACK_VALIDATION_MESSAGE
        detail.append(
            {
                "loc": _safe_location(error.get("loc", ()), names, safe_type),
                "msg": message,
                "type": safe_type,
            }
        )
    return detail


@app.exception_handler(RequestValidationError)
async def fhir_validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/fhir/"):
        return JSONResponse(
            status_code=422,
            content=create_operation_outcome(
                code="invalid", diagnostics="Invalid FHIR request parameters"
            ),
            media_type="application/fhir+json",
        )

    return JSONResponse(
        status_code=422,
        content={"detail": safe_validation_detail(exc.errors(), request.scope.get("route"))},
    )


UNAVAILABLE_DETAIL = "Service temporarily unavailable"


async def database_unavailable_handler(request: Request, exc: Exception) -> Response:
    """
    503 with Retry-After for an established temporary connectivity failure that happened
    before any commit (see `retryable_unavailability`). The body is fixed and the exception
    text is never logged. Anything else is re-raised untouched, so it still reaches Starlette's
    generic 500 and the boundary's one-line log with its original frames.
    """
    reason = retryable_unavailability(exc)
    if reason is None:
        raise exc
    method = request.method if request.method in ALLOWED_METHODS else "OTHER"
    ERROR_LOGGER.warning(
        "database unavailable reason=%s method=%s route=%s",
        reason,
        method,
        route_template(request.scope),
    )
    headers = {"Retry-After": str(RETRY_AFTER_SECONDS[reason])}
    if request.url.path.startswith("/fhir/"):
        return JSONResponse(
            status_code=503,
            content=create_operation_outcome(code="transient", diagnostics=UNAVAILABLE_DETAIL),
            media_type="application/fhir+json",
            headers=headers,
        )
    return JSONResponse(status_code=503, content={"detail": UNAVAILABLE_DETAIL}, headers=headers)


for _unavailable in (sa_exc.TimeoutError, sa_exc.OperationalError, psycopg.OperationalError):
    app.add_exception_handler(_unavailable, database_unavailable_handler)


# Routers are included in this order, which is also the order of the
# operations in the OpenAPI document.
app.include_router(system.router)
app.include_router(audit_logs.router)
app.include_router(patients.router)
app.include_router(fhir_routes.router)
app.include_router(hl7.router)
app.include_router(providers.router)
app.include_router(appointments.router)
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(identity.router)
app.include_router(metrics_routes.router)
