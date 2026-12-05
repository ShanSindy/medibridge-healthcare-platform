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
import re
import sys
import time
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import exc as sa_exc
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import db_engine
from db_errors import sqlstate
from fhir import create_operation_outcome
from routers import appointments, audit_logs, auth, dashboard, hl7, patients, providers, system
from routers import fhir as fhir_routes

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


class SafeFastAPI(FastAPI):
    """FastAPI with the unexpected-error boundary outside Starlette's error middleware.
    The stack is built by the app, so uvicorn and TestClient both use it."""

    def build_middleware_stack(self) -> ASGIApp:
        return UnexpectedErrorBoundary(super().build_middleware_stack())


app = SafeFastAPI(lifespan=lifespan)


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

    return await request_validation_exception_handler(request, exc)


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
