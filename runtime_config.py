"""
Fail-closed runtime configuration checks.

Two groups of checks:

- Token settings, validated wherever they are read (token_service at import). A signing key must be
  at least 48 characters, must not be a placeholder (a value starting with "replace", any case), and
  must use at least 12 distinct characters, so a repeated-character key is refused. The threshold is
  below the alphabet size on purpose: a 64-character hexadecimal key from a secure random source
  has fewer than 16 distinct characters about one time in four. The access token lifetime must be a
  whole number of minutes from 1 to 1440 (one day).

- Production checks, run at application start (main). In production, test-only settings are
  refused: the superuser override for the disposable test database, and an empty database password.
  Production also requires the token settings above to be valid.

Every message is fixed and never echoes a configured value.
"""

from http_policy import ConfigurationError, environment_name

MIN_SIGNING_KEY_LENGTH = 48
MIN_DISTINCT_KEY_CHARACTERS = 12
MAX_TOKEN_LIFETIME_MINUTES = 1440
PLACEHOLDER_PREFIX = "replace"

__all__ = [
    "ConfigurationError",
    "parse_token_lifetime",
    "validate_production",
    "validate_runtime_configuration",
    "validate_signing_key",
]


def validate_signing_key(key: str) -> str:
    if len(key) < MIN_SIGNING_KEY_LENGTH:
        raise ConfigurationError(
            f"JWT_SECRET_KEY must be at least {MIN_SIGNING_KEY_LENGTH} characters"
        )
    if key.strip().lower().startswith(PLACEHOLDER_PREFIX):
        raise ConfigurationError("JWT_SECRET_KEY is a placeholder; set a generated random key")
    if len(set(key)) < MIN_DISTINCT_KEY_CHARACTERS:
        raise ConfigurationError(
            f"JWT_SECRET_KEY must use at least {MIN_DISTINCT_KEY_CHARACTERS} distinct characters"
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
