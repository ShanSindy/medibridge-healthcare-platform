"""
Adds users.credentials_version (P5-M2A).

The version starts at 1 and is incremented, in the same transaction as a credential or
account-state change, by later revisions. It is INTEGER, so PostgreSQL itself bounds it to
2147483647; an increment past that fails with SQLSTATE 22003 and is never wrapped. The
column is NOT NULL with a constant default, so existing rows receive 1 without a table
rewrite on supported PostgreSQL versions. ALTER TABLE still takes an ACCESS EXCLUSIVE lock
on users, so the lock and statement waits are bounded here: the upgrade fails rather than
queue behind other sessions.

Runs only through alembic/env.py, which checks the database state and the result. Nothing
here changes migrate.py or the historical migrations.
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_credentials_version"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Transaction-local (the migration runs in one transaction).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column(
        "users",
        sa.Column("credentials_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.create_check_constraint(
        "users_credentials_version_positive", "users", "credentials_version >= 1"
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading credentials_version is not supported.")
