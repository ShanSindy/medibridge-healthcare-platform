"""
Limits on what one authenticated HL7 sender can make MediBridge do and store.

- A rate: messages per minute for each sending account, counted before anything is stored.
- A backlog: records still unresolved (received, quarantined or failed) for each account. At the
  limit, a message with no record yet is refused and nothing is stored; one already recorded can
  still be resent.

Both answer with Retry-After, so a sender keeps its message and sends it again. The rate is held in
this process's memory: it is per API process and empties on restart. Unauthenticated requests
reach neither and store nothing.
"""

import os

from http_policy import ConfigurationError
from rate_limit import FixedWindowLimiter

# Setting: (default, highest). The lowest is 1.
SETTINGS = {
    "HL7_MESSAGES_PER_MINUTE": (120, 6000),
    "HL7_UNRESOLVED_LIMIT": (5000, 1_000_000),
}
BACKLOG_RETRY_SECONDS = 300


class Backlogged(Exception):
    """The account has too many unresolved records for another to be stored."""

    def __init__(self):
        super().__init__(
            "Too many messages from this sender are unresolved. An operator must clear them; "
            "send this message again later."
        )


def setting(name: str, environ=None) -> int:
    environ = os.environ if environ is None else environ
    default, highest = SETTINGS[name]
    raw = (environ.get(name) or "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= highest:
        raise ConfigurationError(f"{name} must be a whole number from 1 to {highest}")
    return int(raw)


def validate_settings(environ) -> None:
    for name in SETTINGS:
        setting(name, environ)


RATE = FixedWindowLimiter(setting("HL7_MESSAGES_PER_MINUTE", {}))


def rate_refusal(user_id: int) -> int:
    """Counts one message. Returns 0 when allowed, otherwise the seconds to wait."""
    RATE.limit = setting("HL7_MESSAGES_PER_MINUTE")
    return RATE.hit(str(user_id))
