"""Fail-closed runtime configuration: signing key, token lifetime and production-only refusals."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

from http_policy import ConfigurationError
from runtime_config import (
    parse_token_lifetime,
    validate_production,
    validate_runtime_configuration,
    validate_signing_key,
)

GOOD_KEY = "Xq7Lp2vR9sT4yU8wZ1aB3cD6eF0gH5jK2mN9pQ4rS7tV1wX3yZ6bC8dE0fG2hJ5k"
ROOT = Path(__file__).resolve().parents[1]


# --- signing key ---------------------------------------------------------------------------


def test_a_generated_random_key_is_accepted():
    assert validate_signing_key(GOOD_KEY) == GOOD_KEY


def test_a_short_key_is_refused_with_the_minimum_length_message():
    with pytest.raises(ConfigurationError) as raised:
        validate_signing_key("x" * 47)
    assert str(raised.value) == "JWT_SECRET_KEY must be at least 48 characters"


@pytest.mark.parametrize(
    "key",
    [
        "replace-with-a-random-test-only-secret-of-48-or-more-characters",
        "REPLACE-ME-generate-a-random-key-of-48-or-more-characters-for-you",
        "  Replace this value before any real use with something random xx",
    ],
)
def test_a_placeholder_key_is_refused_even_when_long_enough(key):
    assert len(key) >= 48
    with pytest.raises(ConfigurationError) as raised:
        validate_signing_key(key)
    assert "placeholder" in str(raised.value)
    assert key not in str(raised.value)


def test_a_repeated_character_key_is_refused_without_echoing_it():
    key = "a" * 60
    with pytest.raises(ConfigurationError) as raised:
        validate_signing_key(key)
    assert "repeated or degenerate pattern" in str(raised.value)
    assert key not in str(raised.value)


@pytest.mark.parametrize(
    "key",
    [
        "abcdefghijkl" * 4,  # a 12-character block repeated: 12 distinct characters, one pattern
        "abcabcab" * 6,  # a partial repeat: smallest period 3, 48 characters
        "a" * 47 + "b",  # one character making up almost the whole key
    ],
)
def test_a_patterned_or_degenerate_key_is_refused_however_many_characters_it_uses(key):
    assert len(key) >= 48
    with pytest.raises(ConfigurationError) as raised:
        validate_signing_key(key)
    assert "repeated or degenerate pattern" in str(raised.value)
    assert key not in str(raised.value)


@pytest.mark.parametrize(
    "key",
    [
        "your-secret-key-Qp8vL2mT9wZXy7Rb4Nc1Hd6Jf3Ks0Ua5Gt8Ye2Wi9Ol",
        "Change-Me-Qp8vL2mT9wZXy7Rb4Nc1Hd6Jf3Ks0Ua5Gt8Ye2Wi9OlAaBbCc",
        "CHANGEME-Qp8vL2mT9wZXy7Rb4Nc1Hd6Jf3Ks0Ua5Gt8Ye2Wi9OlAaBbCcDd",
        "secret-key-here-Qp8vL2mT9wZXy7Rb4Nc1Hd6Jf3Ks0Ua5Gt8Ye2Wi9OlAa",
    ],
)
def test_a_known_default_phrase_is_refused_even_with_varied_characters(key):
    assert len(key) >= 48
    with pytest.raises(ConfigurationError) as raised:
        validate_signing_key(key)
    assert "placeholder" in str(raised.value)
    assert key not in str(raised.value)


def test_a_non_repeating_hexadecimal_key_with_fewer_than_sixteen_characters_is_accepted():
    # openssl rand -hex 32 (used by CI) can omit a hex digit, so a 64-character key may use only 15
    # distinct characters. The key is derived from a fixed seed, so it does not repeat a pattern.
    import hashlib

    digest = hashlib.sha256(b"synthetic-signing-key").digest() + hashlib.sha512(b"seed").digest()
    key = "".join("0123456789abcde"[byte % 15] for byte in digest)[:64]
    assert len(set(key)) < 16
    assert validate_signing_key(key) == key


def test_secure_random_hexadecimal_keys_in_the_ci_shape_are_accepted():
    # The same generation CI uses (openssl rand -hex 32), sampled repeatedly.
    for _ in range(500):
        validate_signing_key(secrets.token_hex(32))


# --- token lifetime -------------------------------------------------------------------------


def test_an_unset_lifetime_defaults_to_thirty_minutes():
    assert parse_token_lifetime(None) == 30
    assert parse_token_lifetime("  ") == 30


@pytest.mark.parametrize("value", ["1", " 1440 ", "60"])
def test_lifetimes_within_bounds_are_accepted(value):
    assert parse_token_lifetime(value) == int(value)


@pytest.mark.parametrize("value", ["0", "1441", "-5", "abc", "1.5", "9" * 25])
def test_lifetimes_out_of_bounds_are_refused_without_echoing_the_value(value):
    with pytest.raises(ConfigurationError) as raised:
        parse_token_lifetime(value)
    assert str(raised.value) in {
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a whole number of minutes",
        "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be from 1 to 1440",
    }


# --- production ----------------------------------------------------------------------------


def test_test_only_superuser_override_is_allowed_outside_production():
    validate_production({"MEDIBRIDGE_ENV": "test", "TEST_DB_ALLOW_SUPERUSER": "1"})
    validate_production({"MEDIBRIDGE_ENV": "development", "TEST_DB_ALLOW_SUPERUSER": "1"})


def test_the_superuser_override_is_refused_in_production():
    with pytest.raises(ConfigurationError) as raised:
        validate_production(
            {"MEDIBRIDGE_ENV": "production", "TEST_DB_ALLOW_SUPERUSER": "1", "DB_PASSWORD": "p"}
        )
    assert str(raised.value) == "TEST_DB_ALLOW_SUPERUSER must not be set in production"


@pytest.mark.parametrize("value", ["", "0"])
def test_an_empty_or_zero_superuser_override_is_not_a_refusal(value):
    validate_production(
        {"MEDIBRIDGE_ENV": "production", "TEST_DB_ALLOW_SUPERUSER": value, "DB_PASSWORD": "p"}
    )


def test_production_requires_a_database_password():
    with pytest.raises(ConfigurationError) as raised:
        validate_production({"MEDIBRIDGE_ENV": "production", "DB_PASSWORD": "   "})
    assert str(raised.value) == "DB_PASSWORD must be set in production"


def test_production_with_a_password_and_no_override_passes():
    validate_runtime_configuration({"MEDIBRIDGE_ENV": "production", "DB_PASSWORD": "secret-x"})


def test_an_unknown_environment_is_refused_with_a_fixed_message():
    with pytest.raises(ConfigurationError) as raised:
        validate_runtime_configuration({"MEDIBRIDGE_ENV": "staging-pii"})
    assert str(raised.value) == "MEDIBRIDGE_ENV must be development, test or production"
    assert "staging-pii" not in str(raised.value)


def test_importing_the_application_in_production_with_the_override_fails_closed():
    env = {k: v for k, v in os.environ.items() if k != "CORS_ALLOWED_ORIGINS"}
    env.update(
        {
            "MEDIBRIDGE_ENV": "production",
            "TEST_DB_ALLOW_SUPERUSER": "1",
            "DB_PASSWORD": "secret-x",
            "JWT_SECRET_KEY": GOOD_KEY,
            "PYTHON_DOTENV_DISABLED": "1",
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode != 0
    assert "TEST_DB_ALLOW_SUPERUSER must not be set in production" in result.stderr
    assert GOOD_KEY not in result.stderr
