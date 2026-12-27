"""
Lets an interface's older ADT^A08 be held instead of overwriting newer information.

- hl7_interfaces.ordered_updates: the operator's statement that MSH-7 can be compared. False
  for every existing interface, so nothing changes until it is switched on.
- hl7_inbound_messages.first_message_time: MSH-7 as first received. Empty for older records.
- hl7_event_watermarks: the newest message time applied, per interface and patient.

The previous application code ignores both and applies updates in arrival order. There is no
downgrade.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

import db_schema
from alembic import op

revision = "0009_hl7_event_order"
down_revision = "0008_hl7_payload_store"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column(
        "hl7_interfaces",
        sa.Column("ordered_updates", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )
    op.add_column("hl7_inbound_messages", sa.Column("first_message_time", sa.String(24)))
    db_schema.head_metadata.tables["hl7_event_watermarks"].create(op.get_bind())


def downgrade() -> None:
    raise NotImplementedError("Downgrade is not supported: restore a verified pre-upgrade backup.")
