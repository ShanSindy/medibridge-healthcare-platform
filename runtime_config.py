"""
Fail-closed runtime configuration checks.

Two groups of checks:

- Token settings, validated wherever they are read (token_service at import). A signing key must
  be at least 48 characters and must pass three exact checks: it is not a placeholder or a known
  default (a value starting with "replace", or containing one of KNOWN_DEFAULT_PHRASES, any case);
  it is not a repeated pattern (a shorter block repeated, so its smallest period is at most half
  the key); and no single character makes up half the key or more. None of these measures entropy:
  the application cannot tell a weak key from a strong one by inspecting it, so keys must come
  from a secure random source. The access token lifetime must be a whole number of minutes from 1
  to 1440 (one day).

- Production checks, run at application start (main). In production, test-only settings are
  refused: the superuser override for the disposable test database, and an empty database password.
  Production also requires the token settings above to be valid.

Every message is fixed and never echoes a configured value.
"""

from collections import Counter

import hl7_payloads
import intake_limits
from http_policy import ConfigurationError, environment_name

MIN_SIGNING_KEY_LENGTH = 48
MAX_TOKEN_LIFETIME_MINUTES = 1440
PLACEHOLDER_PREFIX = "replace"
# Lower-case phrases of defaults and examples found in documentation and tutorials.
KNOWN_DEFAULT_PHRASES = (
    "changeme",
    "change-me",
    "change_me",
    "your-secret",
    "your_secret",
    "your-256-bit",
    "secret-key-here",
    "generate-a-random",
    "placeholder",
)

__all__ = [
    "ConfigurationError",
    "parse_token_lifetime",
    "validate_production",
    "validate_runtime_configuration",
    "validate_signing_key",
]


def _smallest_period(text: str) -> int:
    """Length of the shortest prefix that repeats to make the whole text (Knuth-Morris-Pratt)."""
    border = [0] * len(text)
    matched = 0
    for i in range(1, len(text)):
        while matched and text[i] != text[matched]:
            matched = border[matched - 1]
        if text[i] == text[matched]:
            matched += 1
        border[i] = matched
    return len(text) - border[-1]


def validate_signing_key(key: str) -> str:
    if len(key) < MIN_SIGNING_KEY_LENGTH:
        raise ConfigurationError(
            f"JWT_SECRET_KEY must be at least {MIN_SIGNING_KEY_LENGTH} characters"
        )
    lowered = key.strip().lower()
    if lowered.startswith(PLACEHOLDER_PREFIX) or any(p in lowered for p in KNOWN_DEFAULT_PHRASES):
        raise ConfigurationError("JWT_SECRET_KEY is a placeholder; set a generated random key")
    # A shorter block repeated at least twice, or one character making up half the key: both are
    # degenerate, whatever their character count.
    most_common = Counter(key).most_common(1)[0][1]
    if _smallest_period(key) <= len(key) // 2 or 2 * most_common >= len(key):
        raise ConfigurationError(
            "JWT_SECRET_KEY is a repeated or degenerate pattern; set a generated random key"
        )
    return key


def parse_token_lifetime(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return 30
    text = raw.strip()
    if not text.isdigit():
        raise ConfigurationError(
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a whole number of minutes"
        )
    minutes = int(text)
    if minutes < 1 or minutes > MAX_TOKEN_LIFETIME_MINUTES:
        raise ConfigurationError(
            f"JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be from 1 to {MAX_TOKEN_LIFETIME_MINUTES}"
        )
    return minutes


def validate_production(environ) -> None:
    """Refuse test-only settings in production. Does nothing outside production."""
    if environment_name(environ) != "production":
        return
    if (environ.get("TEST_DB_ALLOW_SUPERUSER") or "").strip() not in ("", "0"):
        raise ConfigurationError("TEST_DB_ALLOW_SUPERUSER must not be set in production")
    if not (environ.get("DB_PASSWORD") or "").strip():
        raise ConfigurationError("DB_PASSWORD must be set in production")


def validate_runtime_configuration(environ) -> None:
    """Every check that applies at application start, in one place."""
    validate_production(environ)
    hl7_payloads.validate_settings(environ)
    intake_limits.validate_settings(environ)
