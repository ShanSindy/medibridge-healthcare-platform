"""
Load the large synthetic demonstration dataset (synthetic_dataset.py) into a MediBridge
database that an operator has deliberately authorized for synthetic demonstrations.

    python seed_synthetic_dataset.py --database medibridge_synth --dry-run
    python seed_synthetic_dataset.py --database medibridge_synth --confirm-synthetic-demo

About 1,000 patients, 50 providers, 5,000 appointments, 10,000 tracked HL7 messages and 15,000
audit events covering twelve months, all fictional. It never updates or deletes anything and
creates no users or passwords: audit events are attributed to users that already exist, so
create at least one administrator first with provision_user.py.

Target authorization is exactly that of seed_demo_data.py and is reused from it, not
reimplemented: --database must equal the configured DB_NAME and the connected database, must not
be a protected name, the connected role and port must match, the session must be READ COMMITTED
with the pinned search_path, and the public schema must carry the operator's marker comment
"medibridge-synthetic-demo-target:<database name>:<database OID>". Every table the dataset fills
(patients, patient_identifiers, providers, appointments, hl7_messages, audit_logs) must be
empty, checked again under lock inside the writing transaction. Everything is written in one
transaction: it commits as a whole or not at all, and the result is verified (row counts, and
that every audit event refers to a record that exists) before COMMIT.

All records are synthetic. Do not use this tool against a database that holds real data. The
audit events carry "synthetic_dataset" in their details; they describe no real operation.
"""

import argparse
import contextlib
import sys
import time
from datetime import datetime

from psycopg import sql
from psycopg.types.json import Jsonb

import seed_demo_data as base
import synthetic_dataset as dataset

EXIT_SEEDED = base.EXIT_SEEDED
EXIT_NO_USERS = 7  # no active administrator exists to attribute audit events to
ACTOR_ROLES = ("admin", "clinician", "scheduler")
MRN_SYSTEM = dataset.MRN_SYSTEM


def table(name: str) -> sql.Identifier:
    return base.table(name)


def fetch_actors(cur) -> dict[str, list[int]]:
    """Active users by role, in id order. Read-only; the command creates no users."""
    cur.execute(
        sql.SQL("SELECT id, role FROM {} WHERE is_active AND role = ANY(%s) ORDER BY id").format(
            table("users")
        ),
        (list(ACTOR_ROLES),),
    )
    actors: dict[str, list[int]] = {role: [] for role in ACTOR_ROLES}
    for user_id, role in cur.fetchall():
        actors[role].append(user_id)
    return actors


def require_admin(actors: dict[str, list[int]]) -> None:
    if not actors["admin"]:
        raise base.SeedRefused(
            "refusing to seed: no active administrator exists to attribute the audit events to. "
            f"Create one with provision_user.py first; {base.NOT_COMMITTED}",
            EXIT_NO_USERS,
        )


def insert_returning(cur, statement, rows) -> list[int]:
    """executemany with RETURNING: the generated ids, in the order of `rows`."""
    cur.executemany(statement, rows, returning=True)
    ids = []
    while True:
        ids.append(cur.fetchone()[0])
        if not cur.nextset():
            return ids


def load(cur, data: dataset.Dataset) -> dict[str, int]:
    """Writes the whole dataset through `cur`; the caller owns the transaction."""
    patient_ids = insert_returning(
        cur,
        sql.SQL(
            "INSERT INTO {} (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, %s, %s, %s) RETURNING id"
        ).format(table("patients")),
        [(p.first_name, p.last_name, p.date_of_birth, p.gender) for p in data.patients],
    )
    cur.executemany(
        sql.SQL("INSERT INTO {} (patient_id, system, value) VALUES (%s, %s, %s)").format(
            table("patient_identifiers")
        ),
        [(pid, MRN_SYSTEM, p.mrn) for pid, p in zip(patient_ids, data.patients, strict=True)],
    )
    provider_ids = insert_returning(
        cur,
        sql.SQL(
            "INSERT INTO {} (first_name, last_name, specialty, email, phone, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id"
        ).format(table("providers")),
        [
            (p.first_name, p.last_name, p.specialty, p.email, p.phone, p.created_at)
            for p in data.providers
        ],
    )
    appointment_ids = insert_returning(
        cur,
        sql.SQL(
            "INSERT INTO {} (patient_id, provider_id, starts_at, ends_at, status, reason, "
            "created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id"
        ).format(table("appointments")),
        [
            (
                patient_ids[a.patient],
                provider_ids[a.provider],
                a.starts_at,
                a.ends_at,
                a.status,
                a.reason,
                a.created_at,
            )
            for a in data.appointments
        ],
    )
    cur.executemany(
        sql.SQL(
            "INSERT INTO {} (sending_application, sending_facility, message_control_id, "
            "message_type, status, received_at) VALUES (%s, %s, %s, %s, %s, %s)"
        ).format(table("hl7_messages")),
        [
            (
                m.sending_application,
                m.sending_facility,
                m.message_control_id,
                m.message_type,
                m.status,
                m.received_at,
            )
            for m in data.hl7_messages
        ],
    )
    ids = {"patient": patient_ids, "provider": provider_ids, "appointment": appointment_ids}
    cur.executemany(
        sql.SQL(
            "INSERT INTO {} (user_id, action, resource_type, resource_id, outcome, details, "
            "created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)"
        ).format(table("audit_logs")),
        [
            (
                e.user_id,
                e.action,
                e.resource_type,
                str(ids[e.resource_type][e.resource_index]),
                e.outcome,
                Jsonb(e.details),
                e.created_at,
            )
            for e in data.audit_events
        ],
    )
    return {
        "patients": len(patient_ids),
        "patient_identifiers": len(patient_ids),
        "providers": len(provider_ids),
        "appointments": len(appointment_ids),
        "hl7_messages": len(data.hl7_messages),
        "audit_logs": len(data.audit_events),
    }


ORPHAN_QUERY = (
    "SELECT count(*) FROM {audit} a WHERE a.resource_type = %s AND NOT EXISTS "
    "(SELECT 1 FROM {target} t WHERE t.id::text = a.resource_id)"
)


def verify_loaded(cur, expected: dict[str, int]) -> None:
    """Inside the writing transaction, before COMMIT: what is there is what was planned."""
    for name, count in expected.items():
        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(table(name)))
        found = cur.fetchone()[0]
        if found != count:
            raise base.SeedRefused(
                f"verification failed: {name} holds {found} rows, expected {count}; "
                f"{base.NOT_COMMITTED}",
                base.EXIT_UNEXPECTED,
            )
    for resource_type, target in (
        ("patient", "patients"),
        ("provider", "providers"),
        ("appointment", "appointments"),
    ):
        cur.execute(
            sql.SQL(ORPHAN_QUERY).format(audit=table("audit_logs"), target=table(target)),
            (resource_type,),
        )
        orphans = cur.fetchone()[0]
        if orphans:
            raise base.SeedRefused(
                f"verification failed: {orphans} audit events refer to a missing "
                f"{resource_type}; {base.NOT_COMMITTED}",
                base.EXIT_UNEXPECTED,
            )


def seed_in_transaction(conn, profile, seed: int, anchor: datetime) -> dict:
    """Locks, checks, generates and writes in the caller's transaction; the caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
                sql.SQL(", ").join(table(name) for name in base.REQUIRED_EMPTY_TABLES)
            )
        )
        occupied = base.nonempty_tables(cur)
        if occupied:
            raise base.SeedRefused(
                f"refusing to seed: these tables already contain rows: {', '.join(occupied)}",
                base.EXIT_NOT_EMPTY,
            )
        actors = fetch_actors(cur)
        require_admin(actors)
        try:
            data = dataset.build_dataset(profile, seed, anchor, actors)
        except ValueError as exc:
            raise base.SeedRefused(
                f"the dataset could not be generated: {exc}; {base.NOT_COMMITTED}",
                base.EXIT_INVALID_ARGUMENTS,
            ) from None
        counts = load(cur, data)
        verify_loaded(cur, counts)
    return {**data.summary(), "digest": data.digest()}


def run_seed(
    target, database, profile, seed, anchor, *, dry_run: bool, out, clock=time.monotonic
) -> int:
    conn = base.open_connection(target, read_only=dry_run)
    try:
        try:
            identity = base.verify_target(conn, target, database, read_only=dry_run)
            out.write(
                f"Verified: database {base.safe_text(identity['database'])} "
                f"(OID {identity['oid']}) as {base.safe_text(identity['role'])}, authorized for "
                "synthetic demonstrations.\n"
            )
            if dry_run:
                with conn.cursor() as cur:
                    occupied = base.nonempty_tables(cur)
                    actors = fetch_actors(cur)
                state = f"tables not empty: {', '.join(occupied)}" if occupied else "tables empty"
                users = f"{len(actors['admin'])} active administrator(s)"
                out.write(
                    f"Dry run: {state}; {users}; nothing was written. This is advisory only: the "
                    "tables are checked again, under lock, when seeding.\n"
                )
                if occupied:
                    return base.EXIT_NOT_EMPTY
                if not actors["admin"]:
                    return EXIT_NO_USERS
                return EXIT_SEEDED
            started = clock()
            summary = seed_in_transaction(conn, profile, seed, anchor)
            elapsed = clock() - started
        except BaseException as exc:
            with contextlib.suppress(Exception):  # COMMIT was never sent
                conn.rollback()
            raise base.failure_before_commit(exc) from None
        base.commit_or_report(conn)
    finally:
        conn.close()
    out.write(f"Summary: {summary}\n")
    out.write(f"Seeded the synthetic dataset in {elapsed:.1f} s; the transaction committed.\n")
    return EXIT_SEEDED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python seed_synthetic_dataset.py",
        description=(
            "Load the large synthetic demonstration dataset into a MediBridge database "
            "authorized for synthetic demonstrations (see docs/synthetic-data.md)."
        ),
        epilog=(
            "Exit codes: 0 seeded (or dry run found empty tables and an administrator), "
            "1 unexpected error, 2 invalid arguments, 3 target refused, not authorized or "
            "insufficient privileges, 4 tables not empty, 5 database unavailable, busy or not "
            "migrated, 6 outcome unknown (check before retrying), 7 no active administrator."
        ),
    )
    parser.add_argument("--database", required=True, help="must equal the configured DB_NAME")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--confirm-synthetic-demo",
        action="store_true",
        help="write the synthetic dataset (required to change anything)",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="check the target in a read-only transaction; no writes",
    )
    parser.add_argument(
        "--anchor",
        type=base.parse_anchor,
        help="reference time: the history ends here, e.g. 2031-01-06T00:00:00+00:00 "
        "(default: today 00:00 UTC)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=dataset.DEFAULT_SEED,
        help=f"generator seed; the same seed and anchor give the same data "
        f"(default {dataset.DEFAULT_SEED})",
    )
    return parser


def main(argv=None, *, environ=None, out=None, profile=dataset.PHASE6) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    anchor = args.anchor or base.default_anchor()
    try:
        target = base.resolve_target(args.database, base.load_settings(environ))
        out.write(
            f"Target: database {base.safe_text(target.dbname)} on {base.safe_text(target.host)}:"
            f"{base.safe_text(target.port)} as {base.safe_text(target.user)}.\n"
        )
        out.write(f"Profile: {profile}; seed {args.seed}; anchor {anchor.isoformat()}.\n")
        return run_seed(
            target, args.database, profile, args.seed, anchor, dry_run=args.dry_run, out=out
        )
    except base.SeedRefused as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return exc.exit_code


if __name__ == "__main__":
    sys.exit(main())
