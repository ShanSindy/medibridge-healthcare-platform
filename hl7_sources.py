"""
Operator tool: declare identifier namespaces and the HL7 interfaces that may submit, and
remove old message store records.

    python hl7_sources.py --database NAME add-namespace --code north \\
        --system https://medibridge.example.org/mrn/north
    python hl7_sources.py --database NAME add-interface --application LAB --facility NORTH \\
        --username north.feed --namespace north --assigning-authority NORTH
    python hl7_sources.py --database NAME deactivate-interface --application LAB --facility NORTH
    python hl7_sources.py --database NAME list
    python hl7_sources.py --database NAME purge-messages --older-than-days 90 [--include-unresolved]

It connects with the DB_* settings, like the application; --database must equal DB_NAME.
Anyone who can run it can decide which account speaks for which source, so it is for
operators with database access and is deliberately not an API.
"""

import argparse
import os
import sys

from dotenv import load_dotenv

import event_order
import hl7_payloads
import identity_service
import interface_credentials
import message_store
from http_policy import ConfigurationError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python hl7_sources.py")
    parser.add_argument("--database", required=True, help="must equal DB_NAME")
    commands = parser.add_subparsers(dest="command", required=True)

    namespace = commands.add_parser("add-namespace")
    namespace.add_argument("--code", required=True)
    namespace.add_argument("--system", required=True, help="URI reported as Identifier.system")
    namespace.add_argument(
        "--no-legacy-identifiers",
        metavar="REASON",
        help="why no unscoped identifier can belong to a patient of this register",
    )

    interface = commands.add_parser("add-interface")
    interface.add_argument("--application", required=True, help="exact MSH-3")
    interface.add_argument("--facility", required=True, help="exact MSH-4")
    interface.add_argument("--username", required=True, help="account that submits")
    interface.add_argument("--namespace", required=True, help="namespace code")
    interface.add_argument("--assigning-authority", help="exact PID-3.4 the sender may state")
    interface.add_argument("--allow-missing-authority", action="store_true")

    review = commands.add_parser(
        "confirm-legacy-review",
        help="let a namespace register despite the unscoped identifiers held now",
    )
    review.add_argument("--namespace", required=True, help="namespace code")
    review.add_argument("--reason", required=True)
    withdraw = commands.add_parser("withdraw-legacy-review", help="hold the namespace again")
    withdraw.add_argument("--namespace", required=True, help="namespace code")

    for name in ("activate-interface", "deactivate-interface"):
        toggle = commands.add_parser(name)
        toggle.add_argument("--application", required=True)
        toggle.add_argument("--facility", required=True)

    issue = commands.add_parser("issue-credential", help="print a new interface credential once")
    issue.add_argument("--application", required=True)
    issue.add_argument("--facility", required=True)
    issue.add_argument("--days", type=int, default=interface_credentials.DEFAULT_DAYS)
    revoke = commands.add_parser("revoke-credential")
    revoke.add_argument("--key-id", required=True)
    for name in ("require-credential", "allow-account-token"):
        switch = commands.add_parser(name)
        switch.add_argument("--application", required=True)
        switch.add_argument("--facility", required=True)

    commands.add_parser("list")

    for name, text in (
        ("show-payload", "print one retained message; audited"),
        ("delete-payload", "delete one retained message; audited"),
    ):
        payload = commands.add_parser(name, help=text)
        payload.add_argument("--message-id", type=int, required=True)
        payload.add_argument("--reason", required=True, help="audited; no patient data")
        if name == "show-payload":
            payload.add_argument("--raw", action="store_true", help="the exact bytes")
    for name, text in (
        ("require-event-order", "hold this sender's older ADT^A08 instead of applying it"),
        ("ignore-event-order", "apply this sender's updates in arrival order"),
        ("reset-event-order", "forget the message times seen from this sender"),
    ):
        order = commands.add_parser(name, help=text)
        order.add_argument("--application", required=True)
        order.add_argument("--facility", required=True)
    expired = commands.add_parser("purge-payloads", help="delete every expired payload now")
    expired.add_argument("--all", action="store_true", help="delete every payload, expired or not")
    expired.add_argument("--reason", required=True, help="audited; no patient data")
    purge = commands.add_parser("purge-messages", help="delete old message store records")
    purge.add_argument("--older-than-days", type=int, required=True)
    purge.add_argument("--include-unresolved", action="store_true")
    purge.add_argument("--application", help="with --facility: only this sender; allows 0 days")
    purge.add_argument("--facility")
    return parser


def _printable(body: bytes) -> bytes:
    """One segment per line, and nothing a terminal would act on."""
    lines = body.decode("utf-8", "backslashreplace").replace("\r\n", "\r").replace("\n", "\r")
    safe = (
        "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in line)
        for line in lines.split("\r")
    )
    return ("\n".join(safe) + "\n").encode("utf-8")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv()
    if os.environ.get("DB_NAME") != args.database:
        print("--database does not match DB_NAME; nothing was changed", file=sys.stderr)
        return 3
    try:
        if args.command == "add-namespace":
            identity_service.add_namespace(args.code, args.system, args.no_legacy_identifiers)
        elif args.command == "add-interface":
            identity_service.add_interface(
                application=args.application,
                facility=args.facility,
                username=args.username,
                namespace=args.namespace,
                assigning_authority=args.assigning_authority,
                allow_missing_authority=args.allow_missing_authority,
            )
        elif args.command == "purge-messages":
            if (args.application is None) != (args.facility is None):
                print("refused: give --application and --facility together", file=sys.stderr)
                return 2
            sender = None if args.application is None else (args.application, args.facility)
            removed = message_store.purge(
                args.older_than_days,
                include_unresolved=args.include_unresolved,
                sender=sender,
            )
            print(f"removed {removed}")
            return 0
        elif args.command in ("require-event-order", "ignore-event-order"):
            event_order.require_order(
                args.application, args.facility, args.command == "require-event-order"
            )
        elif args.command == "reset-event-order":
            print(f"removed {event_order.reset(args.application, args.facility)}")
            return 0
        elif args.command == "show-payload":
            body = hl7_payloads.read_payload(args.message_id, args.reason)
            if body is None:
                print("refused: no payload is retained for that message", file=sys.stderr)
                return 2
            sys.stdout.buffer.write(body if args.raw else _printable(body))
            return 0
        elif args.command == "delete-payload":
            if not hl7_payloads.delete_payload(args.message_id, args.reason):
                print("refused: no payload is retained for that message", file=sys.stderr)
                return 2
        elif args.command == "purge-payloads":
            print(f"removed {hl7_payloads.purge(args.reason, everything=args.all)}")
            return 0
        elif args.command == "confirm-legacy-review":
            identity_service.confirm_legacy_review(args.namespace, args.reason)
        elif args.command == "withdraw-legacy-review":
            identity_service.withdraw_legacy_review(args.namespace)
        elif args.command == "issue-credential":
            credential = interface_credentials.issue(args.application, args.facility, args.days)
            print(f"Authorization: {interface_credentials.SCHEME} {credential}")
            return 0
        elif args.command == "revoke-credential":
            interface_credentials.revoke(args.key_id)
        elif args.command in ("require-credential", "allow-account-token"):
            interface_credentials.require_credential(
                args.application, args.facility, args.command == "require-credential"
            )
        elif args.command == "list":
            for row in identity_service.list_namespaces():
                note, through = row["legacy_review_note"], row["legacy_reviewed_through"]
                print(
                    f"namespace {row['code']!r} {row['system']!r} "
                    f"legacy_review={note!r} through_identifier={through}"
                )
            for row in interface_credentials.list_credentials():
                print("credential " + " ".join(f"{name}={value!s}" for name, value in row.items()))
            for row in identity_service.list_interfaces():
                print("interface " + " ".join(f"{name}={value!r}" for name, value in row.items()))
            return 0
        else:
            identity_service.set_interface_active(
                args.application, args.facility, args.command == "activate-interface"
            )
    except (identity_service.ConfigurationRefused, ConfigurationError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
