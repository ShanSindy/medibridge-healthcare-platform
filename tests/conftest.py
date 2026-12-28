"""
Guard for pytest runs that would bypass the repository-root conftest.py.

pytest only loads the root conftest.py (which creates the disposable test
database) when the run's root directory is the repository root. Started from
inside `tests/`, possibly with PYTHONPATH pointing at the repository, the
tests could otherwise import the application and reach whatever database the
development `.env` names. Import failures are not relied on for safety.

tests/isolation_guard.py (loaded through addopts) performs the same check
and also covers --noconftest, which disables this file.
"""

import os
import sys

import pytest

# Applied as soon as this file is imported, before any test module imports
# the application: the development `.env` must never be loaded by a test run.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"

ISOLATION_ATTRIBUTE = "_medibridge_database_isolation"  # set by the root conftest.py


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Each test starts with empty rate-limit windows, so requests never throttle other tests."""
    import intake_limits
    import main
    import metrics

    main.RATE_LIMITER.reset()
    intake_limits.RATE.reset()
    metrics.reset()
    yield
    main.RATE_LIMITER.reset()
    intake_limits.RATE.reset()


# Modules that test how HL7 messages are read and applied, using many made-up senders. For them
# only, source resolution is stood in: every sender is trusted and its identifiers use one scoped
# system, so unscoped identifiers still block as they do in production. Source authorization and
# namespaces are tested with real configuration in test_identity_*.py and the interoperability demo.
# The stand-in is cleared of the legacy hold, which test_identity_legacy_hold.py covers.
STAND_IN_SYSTEM = "urn:medibridge:test:any-sender"
_ANY_SENDER_MODULES = frozenset(
    {
        "test_api_contract",
        "test_appointment_schedule",
        "test_hl7_api",
        "test_hl7_authorization",
        "test_hl7_control_id_conflict",
        "test_hl7_parsing_correctness",
        "test_hl7_service",
        "test_hl7_transactions",
        "test_hl7_version_policy",
        "test_main",
        "test_patient_reads",
        "test_patient_writes",
        "test_pg_concurrency",
        "test_pg_hl7_request_limits",
        "test_pg_write_audit",
        "test_privacy_minimization",
        "test_request_limits",
    }
)


@pytest.fixture(autouse=True)
def _any_sender(request, monkeypatch):
    if request.module.__name__.rsplit(".", 1)[-1] not in _ANY_SENDER_MODULES:
        return
    import hl7_service
    from identity_service import Source

    monkeypatch.setattr(
        hl7_service, "resolve_source", lambda *args: Source(0, STAND_IN_SYSTEM, sys.maxsize)
    )


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    if not getattr(config, ISOLATION_ATTRIBUTE, False):
        raise pytest.UsageError(
            "The repository-root conftest.py was not loaded, so no disposable test "
            "database was set up. Run pytest from the repository root, for example: "
            "python -m pytest tests/test_main.py"
        )
