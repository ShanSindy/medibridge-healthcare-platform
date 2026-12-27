"""
Adds the durable inbound message store (ADR 0006, decision 2).

- hl7_inbound_messages: one row per account, sender, control ID and content, with its
  processing status. Metadata only: the payload is never stored.
- hl7_inbound_attempts: the outcome of each delivery, bounded per message.

Only new tables; no existing row is read or changed, and nothing is backfilled: messages
received before this revision have no row. The previous application code does not use the
tables, so it keeps working, without recording anything in them. There is no downgrade.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

from alembic import op

revision = "0006_hl7_message_store"
down_revision = "0005_source_identity"
branch_labels = None
depends_on = None

_TIMESTAMPTZ = sa.TIMESTAMP(timezone=True)
_STATUSES = "status IN ('received', 'processed', 'rejected', 'quarantined', 'failed')"


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def _now(name: str) -> sa.Column:
    return sa.Column(
        name, _TIMESTAMPTZ, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )


def _text(name: str, length: int) -> sa.Column:
    return sa.Column(name, sa.String(length), nullable=False, server_default=sa.text("''"))


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.create_table(
        "hl7_inbound_messages",
        _id(),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        # No foreign keys: the record outlives the account and interface it names.
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("interface_id", sa.Integer()),
        _text("sending_application", 227),
        _text("sending_facility", 227),
        _text("message_control_id", 199),
        _text("message_type", 10),
        sa.Column("payload_sha256", sa.Text(), nullable=False),
        sa.Column("payload_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'received'")),
        sa.Column("error_code", sa.String(40)),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        _now("first_received_at"),
        _now("last_received_at"),
        sa.PrimaryKeyConstraint("id", name="hl7_inbound_messages_pkey"),
        sa.UniqueConstraint(
            "user_id",
            "sending_application",
            "sending_facility",
            "message_control_id",
            "payload_sha256",
            name="uq_hl7_inbound_messages_identity",
        ),
        sa.CheckConstraint(_STATUSES, name="hl7_inbound_messages_status"),
        sa.CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'", name="hl7_inbound_messages_digest_format"
        ),
    )
    op.create_index(
        "idx_hl7_inbound_messages_status", "hl7_inbound_messages", ["status", "id"], unique=False
    )
    op.create_index(
        "idx_hl7_inbound_messages_last_received",
        "hl7_inbound_messages",
        ["last_received_at"],
        unique=False,
    )
    op.create_table(
        "hl7_inbound_attempts",
        _id(),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("error_code", sa.String(40)),
        _now("attempted_at"),
        sa.PrimaryKeyConstraint("id", name="hl7_inbound_attempts_pkey"),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["hl7_inbound_messages.id"],
            name="hl7_inbound_attempts_message_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "idx_hl7_inbound_attempts_message", "hl7_inbound_attempts", ["message_id"], unique=False
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading the HL7 message store is not supported.")
