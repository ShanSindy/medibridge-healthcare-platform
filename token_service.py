import os
from datetime import UTC, datetime, timedelta

import jwt
from dotenv import load_dotenv

load_dotenv()

JWT_SECRET_KEY = os.environ["JWT_SECRET_KEY"]
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

if len(JWT_SECRET_KEY) < 48:
    raise ValueError("JWT_SECRET_KEY must be at least 48 characters")

if JWT_ACCESS_TOKEN_EXPIRE_MINUTES <= 0:
    raise ValueError("JWT token lifetime must be positive")


# The credential version is stored in an INTEGER column (users.credentials_version).
MAX_CREDENTIALS_VERSION = 2147483647


def _valid_credentials_version(value) -> bool:
    return type(value) is int and 1 <= value <= MAX_CREDENTIALS_VERSION


def create_access_token(user_id: int, credentials_version: int) -> str:
    """
    Create a signed JWT access token for a user.

    The `cv` claim binds the token to the account's credential version at the moment it was
    issued. Any later credential or account-state change increments the stored version, and
    get_current_user then rejects the token.
    """

    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if not _valid_credentials_version(credentials_version):
        raise ValueError("credentials_version must be an integer from 1 to 2147483647")

    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES)

    payload = {
        "sub": str(user_id),
        "cv": credentials_version,
        "iat": now,
        "nbf": now,
        "exp": expires_at,
        "type": "access",
    }

    return jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )


def verify_access_token(token: str) -> dict | None:
    """Validate a JWT access token and return its claims."""

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            options={
                "require": ["sub", "cv", "iat", "nbf", "exp", "type"],
            },
            leeway=5,
        )

        if payload.get("type") != "access":
            return None

        subject = payload.get("sub")

        if not isinstance(subject, str) or not subject.isdecimal():
            return None

        if int(subject) <= 0:
            return None

        if not _valid_credentials_version(payload.get("cv")):
            return None

        return payload

    except jwt.PyJWTError:
        return None
