"""
HL7 intake metrics in the Prometheus text format, without a client library.

Every label value comes from a fixed set in this code: no identifier, sender field, user or
message content is ever a label or a value. Counters and timings live in this process's memory,
so they start at zero when it restarts and each API process reports its own.
"""

import os
import threading
from collections import Counter

from sqlalchemy import column, func, select, table

from db_engine import read_only_connection

OUTCOMES = (
    "created",
    "updated",
    "already_exists",
    "duplicate",
    "conflict",
    "reconciliation_required",
    "stale_update",
    "source_not_authorized",
    "unknown_patient",
    "unsupported_profile",
    "invalid_message",
    "invalid_encoding",
    "rate_limited",
    "backlogged",
    "database_unavailable",
    "processing_error",
)
BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
UNRESOLVED = ("received", "quarantined", "failed")
MESSAGES = table("hl7_inbound_messages", column("status"))

_lock = threading.Lock()
_counts: Counter = Counter()
_buckets: Counter = Counter()
_seconds = 0.0


def enabled(environ=None) -> bool:
    environ = os.environ if environ is None else environ
    return (environ.get("METRICS_ENABLED") or "").strip().lower() in ("1", "true")


def reset() -> None:
    global _seconds
    with _lock:
        _counts.clear()
        _buckets.clear()
        _seconds = 0.0


def received() -> None:
    """A message's receipt committed. It says nothing about what became of it."""
    with _lock:
        _counts["received"] += 1


def credential_refused() -> None:
    with _lock:
        _counts["credential_refused"] += 1


def outcome(name: str, seconds: float) -> None:
    global _seconds
    with _lock:
        _counts["outcome", name if name in OUTCOMES else "processing_error"] += 1
        _counts["timed"] += 1
        _seconds += seconds
        for bound in BUCKETS:
            if seconds <= bound:
                _buckets[bound] += 1


def _unresolved() -> dict | None:
    """Records waiting on a retry or a person, or None if the database cannot say."""
    try:
        with read_only_connection() as conn:
            # A slow or locked table costs the scrape its gauge, not its counters.
            conn.execute(select(func.set_config("statement_timeout", "2s", True)))
            found = dict(
                conn.execute(
                    select(MESSAGES.c.status, func.count())
                    .where(MESSAGES.c.status.in_(UNRESOLVED))
                    .group_by(MESSAGES.c.status)
                ).all()
            )
    except Exception:
        return None
    return {status: found.get(status, 0) for status in UNRESOLVED}


def render() -> str:
    with _lock:
        counts, buckets, seconds = dict(_counts), dict(_buckets), _seconds
    timed = counts.get("timed", 0)
    lines = [
        "# TYPE medibridge_hl7_received_total counter",
        f"medibridge_hl7_received_total {counts.get('received', 0)}",
        "# TYPE medibridge_hl7_credential_refused_total counter",
        f"medibridge_hl7_credential_refused_total {counts.get('credential_refused', 0)}",
        "# TYPE medibridge_hl7_outcomes_total counter",
        *(
            f'medibridge_hl7_outcomes_total{{outcome="{name}"}} {counts.get(("outcome", name), 0)}'
            for name in OUTCOMES
        ),
        "# TYPE medibridge_hl7_intake_seconds histogram",
        *(
            f'medibridge_hl7_intake_seconds_bucket{{le="{bound}"}} {buckets.get(bound, 0)}'
            for bound in BUCKETS
        ),
        f'medibridge_hl7_intake_seconds_bucket{{le="+Inf"}} {timed}',
        f"medibridge_hl7_intake_seconds_sum {seconds:.6f}",
        f"medibridge_hl7_intake_seconds_count {timed}",
    ]
    unresolved = _unresolved()
    if unresolved is not None:
        lines.append("# TYPE medibridge_hl7_unresolved_records gauge")
        lines.extend(
            f'medibridge_hl7_unresolved_records{{status="{status}"}} {count}'
            for status, count in unresolved.items()
        )
    return "\n".join(lines) + "\n"
