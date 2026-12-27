"""
Adds hl7_messages.payload_sha256.

A SHA-256 of the accepted message (see hl7_parser.message_digest), written in the same
transaction as the tracking row. A later message with the same sender and control ID is a
duplicate only if its digest matches; otherwise it is refused as a conflict.

The column is nullable without a default, so no row is rewritten and rows recorded before
this revision keep NULL: their content is unknown and they stay plain duplicates. The
previous application code ignores the column, but the previous release's migration step
refuses a database at a revision it does not know, so rolling back the whole stack needs a
backup taken before the upgrade. ALTER TABLE takes an ACCESS EXCLUSIVE lock, so lock and
statement waits are bounded. Downgrading is not supported.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

from alembic import op

revision = "0004_hl7_message_digest"
down_revision = "0003_appointment_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column("hl7_messages", sa.Column("payload_sha256", sa.Text(), nullable=True))
    op.create_check_constraint(
        "hl7_messages_payload_sha256_format",
        "hl7_messages",
        "payload_sha256 ~ '^[0-9a-f]{64}$'",
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading hl7_messages.payload_sha256 is not supported.")
