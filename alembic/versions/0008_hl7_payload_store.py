"""
Restricted retention of HL7 message payloads, kept apart from their metadata.

Additive: one new table, empty at first. Messages recorded before this revision have no payload.

Downgrade is not supported: recover from a verified pre-upgrade backup.

Revision ID: 0008_hl7_payload_store
Revises: 0007_interface_credentials
"""

import db_schema
from alembic import op

revision = "0008_hl7_payload_store"
down_revision = "0007_interface_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db_schema.head_metadata.tables["hl7_inbound_payloads"].create(op.get_bind())


def downgrade() -> None:
    raise NotImplementedError("Downgrade is not supported: restore a verified pre-upgrade backup.")
