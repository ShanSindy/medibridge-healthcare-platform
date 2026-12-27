"""
Request body size limits, enforced on the bytes the application actually receives.

Every request has a body limit: the route's own limit when one is listed, otherwise the default.
A declared Content-Length above the limit is refused before the application runs, so no route
reads the body and no protected change is made. An undeclared or chunked body is counted as it
arrives; the first chunk that takes the total past the limit stops the application and the
client receives one fixed 413 response.

The wrapper is a pure ASGI layer. It forwards every message unchanged while the total stays within
the limit, and it never buffers a body. Its rejection signal derives from BaseException, so
Starlette's error middleware (which handles Exception only) cannot turn it into a 500 response, and
the unexpected-error boundary does not log it as an unexpected error.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_BODY_LIMIT = 1024 * 1024
BODY_LIMITS: dict[tuple[str, str], int] = {
    ("POST", "/auth/login"): 16 * 1024,
    ("POST", "/hl7/adt"): 1024 * 1024,
    ("POST", "/hl7/interface/adt"): 1024 * 1024,
}

TOO_LARGE_BODY = b'{"detail":"Request body is too large."}'
INVALID_LENGTH_BODY = b'{"detail":"Invalid Content-Length header."}'


class _BodyTooLarge(BaseException):
    """Stops the application when a streamed body passes the limit. Never leaves this module."""


def body_limit(method: str, path: str) -> int:
    return BODY_LIMITS.get((method.upper(), path), DEFAULT_BODY_LIMIT)


def _declared_length(headers: list[tuple[bytes, bytes]]) -> int | None:
    """The single declared length, None when absent. Conflicting or malformed values are invalid."""
    values = {value for name, value in headers if name.lower() == b"content-length"}
    if not values:
        return None
    if len(values) != 1:
        raise ValueError("conflicting Content-Length")
    raw = next(iter(values)).strip()
    if not raw.isdigit() or len(raw) > 18:
        raise ValueError("malformed Content-Length")
    return int(raw)


async def _send_json(send: Send, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = body_limit(scope["method"], scope.get("path", ""))
        try:
            declared = _declared_length(scope.get("headers", []))
        except ValueError:
            await _send_json(send, 400, INVALID_LENGTH_BODY)
            return
        if declared is not None and declared > limit:
            await _send_json(send, 413, TOO_LARGE_BODY)
            return

        state = {"received": 0, "started": False}

        async def limited_receive() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                state["received"] += len(message.get("body", b""))
                if state["received"] > limit:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                state["started"] = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            # A response already begun cannot be replaced. Otherwise exactly one 413 is sent.
            if not state["started"]:
                await _send_json(send, 413, TOO_LARGE_BODY)
