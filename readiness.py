"""
Readiness: can this process serve requests that need the database?

Liveness (GET /health) only says the process is up. Readiness (GET /ready) runs one read-only
`SELECT 1` through the shared pool, so it also exercises the connection settings, the network
path, the credentials and the pool. It is meant for a load balancer or orchestrator, which should
stop sending traffic to an instance that fails it and should not restart it for that alone.

Bounds:

- The caller waits at most TIMEOUT_SECONDS. The check runs on one worker thread; a result that
  does not arrive in time counts as "not ready".
- At most one check is ever in flight. While an earlier one is still running (a hung connect, an
  exhausted pool), further probes answer "not ready" at once instead of starting more threads or
  taking more connections. The worker is freed by the engine's own bounds: the connect timeout,
  the pool timeout and the statement timeout set below.
- The statement is read-only (PostgreSQL's own read-only transaction), takes no lock, and writes
  no audit event. It never runs a migration or looks at the schema.

The answer is a fixed body. It never contains a host, port, user, database name or error text:
the unauthenticated caller learns only ready or not.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from db_engine import read_only_connection

TIMEOUT_SECONDS = 2.0
STATEMENT_TIMEOUT_MS = 2000

logger = logging.getLogger("medibridge.readiness")


def _probe() -> None:
    """One read-only round trip to the database. Raises on any failure."""
    with read_only_connection() as conn:
        # Transaction-local and stricter than the engine's: a stuck statement frees the worker.
        conn.exec_driver_sql(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}")
        conn.exec_driver_sql("SELECT 1")


class ReadinessCheck:
    """Runs the probe on one worker, at most one at a time, with a deadline for the caller."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="readiness")
        self._pending = None

    def is_ready(self) -> bool:
        with self._lock:
            if self._pending is not None and not self._pending.done():
                return False  # the earlier check has not finished: do not start another
            self._pending = future = self._executor.submit(_probe)
        try:
            future.result(timeout=TIMEOUT_SECONDS)
        except BaseException as exc:  # a timeout, a database error or a configuration error
            # Only the exception class is logged: its message can name a host or a user.
            logger.warning("readiness check failed: %s", type(exc).__name__)
            return False
        return True


_state = ReadinessCheck()


def is_ready() -> bool:
    return _state.is_ready()
