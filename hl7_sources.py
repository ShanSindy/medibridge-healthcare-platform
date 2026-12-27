"""
Operator tool: declare identifier namespaces and the HL7 interfaces that may submit, and
remove old message store records.

    python hl7_sources.py --database NAME add-namespace --code north \\
        --system https://medibridge.example.org/mrn/north
    python hl7_sources.py --database NAME add-interface --application LAB --facility NORTH \\
        --username north.feed --namespace north --assigning-authority NORTH
    python hl7_sources.py --database NAME deactivate-interface --application LAB --facility NORTH
    python hl7_sources.py --database NAME list
    python hl7_sources.py --database NAME purge-messages --older-than-days 90

It connects with the DB_* settings, like the application; --database must equal DB_NAME.
Anyone who can run it can decide which account speaks for which source, so it is for
operators with database access and is deliberately not an API.
"""

import argparse
import os
import sys

from dotenv import load_dotenv

import identity_service
import message_store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python hl7_sources.py")
    parser.add_argument("--database", required=True, help="must equal DB_NAME")
    commands = parser.add_subparsers(dest="command", required=True)

    namespace = commands.add_parser("add-namespace")
    namespace.add_argument("--code", required=True)
    namespace.add_argument("--system", required=True, help="URI reported as Identifier.system")

    interface = commands.add_parser("add-interface")
    interface.add_argument("--application", required=True, help="exact MSH-3")
    interface.add_argument("--facility", required=True, help="exact MSH-4")
    interface.add_argument("--username", required=True, help="account that submits")
    interface.add_argument("--namespace", required=True, help="namespace code")
    interface.add_argument("--assigning-authority", help="exact PID-3.4 the sender may state")
    interface.add_argument("--allow-missing-authority", action="store_true")

    for name in ("activate-interface", "deactivate-interface"):
        toggle = commands.add_parser(name)
        toggle.add_argument("--application", required=True)
        toggle.add_argument("--facility", required=True)

    commands.add_parser("list")

    purge = commands.add_parser("purge-messages", help="delete old message store records")
    purge.add_argument("--older-than-days", type=int, required=True)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv()
    if os.environ.get("DB_NAME") != args.database:
        print("--database does not match DB_NAME; nothing was changed", file=sys.stderr)
        return 3
    try:
        if args.command == "add-namespace":
            identity_service.add_namespace(args.code, args.system)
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
            if args.older_than_days < 1:
                print("refused: keep at least one day", file=sys.stderr)
                return 2
            print(f"removed {message_store.purge(args.older_than_days)}")
            return 0
        elif args.command == "list":
            for row in identity_service.list_namespaces():
                print(f"namespace {row['code']!r} {row['system']!r}")
            for row in identity_service.list_interfaces():
                print("interface " + " ".join(f"{name}={value!r}" for name, value in row.items()))
            return 0
        else:
            identity_service.set_interface_active(
                args.application, args.facility, args.command == "activate-interface"
            )
    except identity_service.ConfigurationRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
