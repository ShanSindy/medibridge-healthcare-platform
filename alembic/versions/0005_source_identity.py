"""
Adds source-scoped patient identity (ADR 0006, decision 1).

- identifier_namespaces: the identifier systems an operator has declared.
- hl7_interfaces: which account may submit for which sending application and facility, and
  which namespace its medical record numbers belong to.
- identity_reconciliations: the history of identifiers moved into a namespace.

Only new tables: no existing row is read, changed or assigned a namespace. Identifiers stored
under the earlier unscoped system stay as they are until someone reconciles them.

The previous application code does not read these tables. It looks identifiers up under the
unscoped system only, so running it after scoped identifiers exist would register the same
patient again: stop HL7 senders before rolling the application back (runbook R8). There is no
downgrade.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

from alembic import op

revision = "0005_source_identity"
down_revision = "0004_hl7_message_digest"
branch_labels = None
depends_on = None

_TIMESTAMPTZ = sa.TIMESTAMP(timezone=True)


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", _TIMESTAMPTZ, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.create_table(
        "identifier_namespaces",
        _id(),
        sa.Column("code", sa.String(63), nullable=False),
        sa.Column("system", sa.String(255), nullable=False),
        # An operator's statement that no unscoped identifier up to legacy_reviewed_through
        # belongs to a patient of this register. NULL until then.
        sa.Column("legacy_review_note", sa.String(500)),
        sa.Column("legacy_reviewed_through", sa.BigInteger()),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="identifier_namespaces_pkey"),
        sa.UniqueConstraint("code", name="uq_identifier_namespaces_code"),
        sa.UniqueConstraint("system", name="uq_identifier_namespaces_system"),
        sa.CheckConstraint("code ~ '^[a-z0-9][a-z0-9_-]*$'", name="identifier_namespaces_code"),
        sa.CheckConstraint(
            "system <> 'https://medibridge.example.org/mrn' AND system ~ '^[a-z][a-z0-9+.-]*:'",
            name="identifier_namespaces_system_scoped",
        ),
        sa.CheckConstraint(
            "(legacy_review_note IS NULL) = (legacy_reviewed_through IS NULL)",
            name="identifier_namespaces_legacy_review",
        ),
    )
    op.create_table(
        "hl7_interfaces",
        _id(),
        sa.Column("sending_application", sa.String(227), nullable=False),
        sa.Column("sending_facility", sa.String(227), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("namespace_id", sa.Integer(), nullable=False),
        sa.Column("assigning_authority", sa.String(227)),
        sa.Column(
            "allow_missing_authority", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="hl7_interfaces_pkey"),
        sa.UniqueConstraint(
            "sending_application", "sending_facility", name="uq_hl7_interfaces_sender"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="hl7_interfaces_user_id_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["namespace_id"],
            ["identifier_namespaces.id"],
            name="hl7_interfaces_namespace_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "assigning_authority IS NOT NULL OR allow_missing_authority",
            name="hl7_interfaces_authority_rule",
        ),
    )
    op.create_table(
        "identity_reconciliations",
        _id(),
        # No foreign keys to the identifier or patient: the history outlives them.
        sa.Column("identifier_id", sa.Integer(), nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=False),
        sa.Column("previous_value", sa.String(100), nullable=False),
        sa.Column("new_value", sa.String(100), nullable=False),
        sa.Column("previous_system", sa.String(255), nullable=False),
        sa.Column("new_system", sa.String(255), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="identity_reconciliations_pkey"),
        sa.CheckConstraint("length(trim(reason)) >= 10", name="identity_reconciliations_reason"),
        sa.CheckConstraint(
            "previous_system <> new_system OR previous_value <> new_value",
            name="identity_reconciliations_changes_identifier",
        ),
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading source-scoped identity is not supported.")
