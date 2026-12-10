"""
Build, or rebuild, the synthetic demonstration database of the local Compose stack.

    python scripts/setup_local_demo.py            # create it if needed, then start the stack on it
    python scripts/setup_local_demo.py --reset    # delete the demonstration database first

Run from the repository root with Docker running and secrets already generated
(scripts/make_local_secrets.py). It only ever creates or drops the database "medibridge_synth";
the "medibridge" database is not touched. All data is invented by seed_synthetic_dataset.py.

One demonstration account per role is created: demo.admin, demo.clinician, demo.scheduler and
demo.viewer. Each gets a random password, written to secrets/demo_<role>_password (git-ignored)
and passed to the provisioning code on standard input, never on a command line. Nothing prints a
password.
"""

import argparse
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "medibridge_synth"
ROLES = ("admin", "clinician", "scheduler", "viewer")
COMPOSE = ["docker", "compose", "--env-file", "deploy/demo.env"]

# provision_user insists on an interactive terminal; here the generated password is handed to
# the same entry point on standard input instead.
PROVISION = (
    "import sys, provision_user as p; password = sys.stdin.readline().rstrip('\\r\\n'); "
    "sys.exit(p.main(sys.argv[1:], read_password=lambda prompt: password))"
)


def say(message):
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def compose(*args, text=None, ok=(0,)):
    result = subprocess.run([*COMPOSE, *args], cwd=ROOT, input=text, text=True)  # noqa: S603
    if result.returncode not in ok:
        sys.exit(f"failed ({result.returncode}): docker compose {' '.join(args[:4])} ...")
    return result.returncode


def psql(*args, text=None):
    compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", "postgres",
            *args, text=text)  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--reset", action="store_true", help=f"drop {DATABASE} first")
    args = parser.parse_args()

    compose("up", "-d", "--wait", "db")
    if args.reset:
        compose("stop", "api", "web")
        psql("-c", f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
    psql(text=(ROOT / "deploy" / "db" / "demo-database.sql").read_text(encoding="utf-8"))
    compose("up", "-d", "--build", "--wait")

    say("Existing accounts and data are kept: 'already exists' messages are expected on a repeat.")
    for role in ROLES:
        secret = ROOT / "secrets" / f"demo_{role}_password"
        if not secret.exists():
            secret.write_text(secrets.token_urlsafe(18), encoding="ascii")
        command = ["run", "--rm", "-T", "--no-deps", "api", "python", "-c", PROVISION,
                   "--database", DATABASE, "--username", f"demo.{role}",
                   "--email", f"demo.{role}@example.org", "--role", role]  # fmt: skip
        if role == "admin":
            command.append("--confirm-admin")
        # Exit code 6: the account already exists, which is fine when running this again.
        compose(*command, text=secret.read_text(encoding="ascii") + "\n", ok=(0, 6))

    psql("-d", DATABASE, text=(
        "SELECT format('COMMENT ON SCHEMA public IS %L', "
        "'medibridge-synthetic-demo-target:' || datname || ':' || oid) "
        "FROM pg_database WHERE datname = current_database()\n\\gexec\n"
    ))  # fmt: skip
    # Exit code 4: the tables already hold data, so the dataset was loaded before.
    loaded = compose(
        "run", "--rm", "-T", "--no-deps", "api", "python", "seed_synthetic_dataset.py",
        "--database", DATABASE, "--confirm-synthetic-demo", ok=(0, 4),
    )  # fmt: skip
    say("dataset already present" if loaded == 4 else "dataset loaded")
    say("Open http://127.0.0.1:8080 and sign in as demo.admin (password file in secrets/).")


if __name__ == "__main__":
    main()
