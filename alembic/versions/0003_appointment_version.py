"""
Adds appointments.version (Phase 6.5).

The version starts at 1 and is incremented, in the same transaction as the change, by every
appointment write that changes the row; clients send the version they last read and the
write is refused when it no longer matches (optimistic concurrency, enforced by the service
under the row lock). It is INTEGER, so PostgreSQL bounds it to 2147483647; an increment past
that fails with SQLSTATE 22003 and is never wrapped. The column is NOT NULL with a constant
default, so existing rows receive 1 without a table rewrite on supported PostgreSQL
versions. ALTER TABLE still takes an ACCESS EXCLUSIVE lock on appointments, so the lock and
statement waits are bounded here: the upgrade fails rather than queue behind other sessions.

Upgrade order for a deployment: run this migration first. The previous application code
ignores the column (it selects explicit columns and its UPDATE statements do not touch it),
so the old version keeps working until the new one is rolled out. The new application code
requires the column. While both versions run, a write by the old code does not bump the
version, so the optimistic check is only reliable once the old code has drained (a short
rolling-deploy window). Downgrading is not supported; restore from a backup instead.

Runs only through alembic/env.py, which checks the database state and the result.
"""

import sqlalchemy as sa

from alembic import op

revision = "0003_appointment_version"
down_revision = "0002_credentials_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column(
        "appointments",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.create_check_constraint("appointments_version_positive", "appointments", "version >= 1")


def downgrade() -> None:
    raise NotImplementedError("Downgrading appointments.version is not supported.")
