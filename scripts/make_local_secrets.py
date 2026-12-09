"""Creates the local secret files that compose.yaml reads. Standard library only.

    python scripts/make_local_secrets.py

Writes ./secrets/ (git-ignored) with four random values: the database superuser password, the two
application role passwords and the JWT signing key. Existing files are never overwritten, so
running it twice is safe. Values are never printed.
Rotating a secret means deleting its file, running this again, and (for a database password) also
running ALTER ROLE inside the database; see docs/deployment/local-deployment.md.
"""

import secrets
import string
import sys
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[1] / "secrets"
ALPHABET = string.ascii_letters + string.digits
# Database passwords stay within [A-Za-z0-9] so the init script needs no quoting; the key is hex.
FILES = {
    "db_superuser_password": lambda: "".join(secrets.choice(ALPHABET) for _ in range(32)),
    "db_migrator_password": lambda: "".join(secrets.choice(ALPHABET) for _ in range(32)),
    "db_app_password": lambda: "".join(secrets.choice(ALPHABET) for _ in range(32)),
    "jwt_secret_key": lambda: secrets.token_hex(32),
}


def main() -> int:
    DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    for name, make in FILES.items():
        path = DIRECTORY / name
        try:
            with path.open("x", encoding="ascii", newline="") as handle:
                handle.write(make())
            # 0644 inside a 0700 directory: the container runs as a non-root user and a
            # bind-mounted secret keeps the host file's mode, so 0600 would lock the container
            # out on a Linux host. Other local users cannot enter the directory.
            path.chmod(0o644)
            sys.stdout.write(f"created secrets/{name}\n")
        except FileExistsError:
            sys.stdout.write(f"kept    secrets/{name} (already exists)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
