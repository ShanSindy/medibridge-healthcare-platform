"""
HTTP response policy: explicit cross-origin access and a fixed set of security headers.

Cross-origin access is opt-in and explicit. CORS_ALLOWED_ORIGINS is a comma-separated list of
exact origins (scheme://host[:port]). When it is unset, development and test environments
allow the Vite development server (localhost:5173, the Vite default port this project does not
override), and production allows no cross-origin access at all. Production never inherits the
development origins, and localhost origins are refused in production.

Credentialed CORS is never enabled: the frontend sends bearer tokens with credentials 'omit',
so no cookie or credentialed request exists to protect. A wildcard origin is refused.

The security headers are added by a pure ASGI wrapper that only edits the response-start
message. It does not buffer the body and it does not replace headers the application set.
"""

from urllib.parse import urlsplit

from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

load_dotenv()

ENVIRONMENTS = ("development", "test", "production")
DEVELOPMENT_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
CORS_METHODS = ("DELETE", "GET", "OPTIONS", "PATCH", "POST", "PUT")
CORS_REQUEST_HEADERS = ("Authorization", "Content-Type")
CORS_EXPOSED_HEADERS = ("X-Total-Count",)
CORS_MAX_AGE_SECONDS = 600

# The interactive HTML documentation loads its scripts and styles from a CDN, so it gets no
# CSP. The OpenAPI JSON document is data without scripts and keeps the API CSP.
DOCS_HTML_PATHS = frozenset({"/docs", "/redoc"})
API_CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'"


class ConfigurationError(ValueError):
    """Invalid configuration. Messages are fixed and never echo a configured value."""


def environment_name(environ) -> str:
    value = (environ.get("MEDIBRIDGE_ENV") or "development").strip().lower()
    if value not in ENVIRONMENTS:
        raise ConfigurationError("MEDIBRIDGE_ENV must be development, test or production")
    return value


def _normalized_origin(item: str, environment: str) -> str:
    invalid = ConfigurationError(
        "CORS_ALLOWED_ORIGINS contains an invalid origin; each origin must be an explicit "
        "http or https scheme://host[:port] value without wildcards, paths, queries or "
        "credentials"
    )
    try:
        parts = urlsplit(item)
        port = parts.port
    except ValueError:
        raise invalid from None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme not in ("http", "https")
        or not host
        or "*" in item
        or parts.path
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
        or any(c.isspace() for c in item)
    ):
        raise invalid
    if environment == "production" and host in LOCAL_HOSTS:
        raise ConfigurationError(
            "CORS_ALLOWED_ORIGINS must not contain localhost origins in production"
        )
    host_text = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host_text}" + (f":{port}" if port is not None else "")


def parse_cors_origins(raw: str | None, environment: str) -> tuple[str, ...]:
    """Explicit origins from configuration, or the environment's default when unset."""
    if raw is None or not raw.strip():
        return () if environment == "production" else DEVELOPMENT_ORIGINS
    origins: list[str] = []
    for item in raw.split(","):
        origin = _normalized_origin(item.strip(), environment)
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)


def http_policy_origins(environ) -> tuple[str, ...]:
    """The active cross-origin allowlist for this environment and configuration."""
    return parse_cors_origins(environ.get("CORS_ALLOWED_ORIGINS"), environment_name(environ))


def wrap_with_http_policy(app: ASGIApp, origins: tuple[str, ...]) -> ASGIApp:
    """
    Wraps the application stack: security headers outside, then CORS (only when origins are
    configured). The app builds this outside Starlette's error middleware, so an unexpected-error
    response from an allowed origin carries the CORS headers and the sanitized body remains
    readable by the browser.
    """
    inner = app
    if origins:
        inner = CORSMiddleware(
            inner,
            allow_origins=list(origins),
            allow_methods=list(CORS_METHODS),
            allow_headers=list(CORS_REQUEST_HEADERS),
            expose_headers=list(CORS_EXPOSED_HEADERS),
            max_age=CORS_MAX_AGE_SECONDS,
            allow_credentials=False,
        )
    return SecurityHeadersMiddleware(inner)


class SecurityHeadersMiddleware:
    """
    Adds fixed security headers to HTTP responses. Headers the application already set are
    kept, except that Cache-Control is mandatory for sensitive responses: a token response, an
    /auth/ response or any response to an authenticated request is always no-store, whatever
    the application set.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        authenticated = any(name == b"authorization" for name, _ in scope.get("headers", []))
        no_store = authenticated or path.startswith("/auth/")
        is_docs_html = path in DOCS_HTML_PATHS

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                additions = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                ]
                if not is_docs_html:
                    additions.append(
                        (b"content-security-policy", API_CONTENT_SECURITY_POLICY.encode())
                    )
                for name, value in additions:
                    if name not in present:
                        headers.append((name, value))
                if no_store:
                    headers = [(n, v) for n, v in headers if n.lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
