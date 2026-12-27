"""
Adds dedicated credentials for HL7 interfaces.

- hl7_interface_credentials: a key id, a SHA-256 of the secret, expiry and revocation.
- hl7_interfaces.requires_credential: refuse the interface's messages from account tokens.
  False for every existing interface, so nothing changes until an operator switches it.

The previous application code ignores both: it accepts account tokens as before and knows no
interface credential. There is no downgrade.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

from alembic import op

revision = "0007_interface_credentials"
down_revision = "0006_hl7_message_store"
branch_labels = None
depends_on = None

_TIMESTAMPTZ = sa.TIMESTAMP(timezone=True)


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column(
        "hl7_interfaces",
        sa.Column(
            "requires_credential", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")
        ),
    )
    op.create_table(
        "hl7_interface_credentials",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("interface_id", sa.Integer(), nullable=False),
        sa.Column("key_id", sa.String(16), nullable=False),
        sa.Column("secret_sha256", sa.Text(), nullable=False),
        sa.Column(
            "created_at", _TIMESTAMPTZ, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("expires_at", _TIMESTAMPTZ, nullable=False),
        sa.Column("revoked_at", _TIMESTAMPTZ),
        sa.PrimaryKeyConstraint("id", name="hl7_interface_credentials_pkey"),
        sa.UniqueConstraint("key_id", name="uq_hl7_interface_credentials_key_id"),
        sa.CheckConstraint(
            "secret_sha256 ~ '^[0-9a-f]{64}$'", name="hl7_interface_credentials_digest_format"
        ),
        sa.ForeignKeyConstraint(
            ["interface_id"],
            ["hl7_interfaces.id"],
            name="hl7_interface_credentials_interface_id_fkey",
            ondelete="RESTRICT",
        ),
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading interface credentials is not supported.")
