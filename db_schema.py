"""
The application schema as SQLAlchemy Core metadata: descriptive only.

The SQL migrations in migrations/ (applied by migrate.py) remain the source of truth
and the only thing that changes a database. Nothing at runtime imports this module or
creates tables from it. tests/test_schema_drift.py checks that this metadata and the
migrated schema are identical, so it can later serve as the target metadata for Alembic.

Every constraint and index is named exactly as the migrations name it, or as PostgreSQL
named it when the migration did not (for example providers_email_key). Server defaults
are written as the migrations wrote them: PostgreSQL stores NOW() and CURRENT_TIMESTAMP
differently, and both occur. The runtime queries keep their own untyped table()
definitions (see the services), which avoid typed bind casts.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, ExcludeConstraint

# Extensions the schema depends on (migration 005).
REQUIRED_EXTENSIONS = frozenset({"btree_gist"})

TIMESTAMPTZ = TIMESTAMP(timezone=True)

# Alembic revisions. The historical schema (migrations 000-007) is the baseline revision;
# revision 0002 adds users.credentials_version, revision 0003 adds appointments.version
# (optimistic concurrency for appointment writes), revision 0004 adds
# hl7_messages.payload_sha256 (conflicting control ID detection), revision 0005 the source-scoped
# identity tables, revision 0006 the inbound message store and revision 0007, the current head,
# interface credentials.
BASELINE_REVISION = "0001_baseline"
CREDENTIALS_REVISION = "0002_credentials_version"
APPOINTMENT_REVISION = "0003_appointment_version"
DIGEST_REVISION = "0004_hl7_message_digest"
IDENTITY_REVISION = "0005_source_identity"
STORE_REVISION = "0006_hl7_message_store"
CREDENTIAL_REVISION = "0007_interface_credentials"
PAYLOAD_REVISION = "0008_hl7_payload_store"
HEAD_REVISION = "0009_hl7_event_order"
REVISIONS = (
    BASELINE_REVISION,
    CREDENTIALS_REVISION,
    APPOINTMENT_REVISION,
    DIGEST_REVISION,
    IDENTITY_REVISION,
    STORE_REVISION,
    CREDENTIAL_REVISION,
    PAYLOAD_REVISION,
    HEAD_REVISION,
)

# The one identifier system used before identifiers were scoped to a source.
UNSCOPED_MRN_SYSTEM = "https://medibridge.example.org/mrn"


def _id(kind=Integer):
    return Column("id", kind, Identity(always=True), nullable=False)


def build_metadata(revision: str = BASELINE_REVISION) -> MetaData:
    """A fresh copy of the schema metadata for `revision` (tests change copies, never the
    shared ones). The default is the historical baseline, which migrate.py builds."""
    if revision not in REVISIONS:
        raise ValueError(f"unknown revision {revision!r}")
    reached = REVISIONS.index(revision)
    metadata = MetaData()

    Table(  # 000
        "patients",
        metadata,
        _id(),
        Column("first_name", String(100), nullable=False),
        Column("last_name", String(100), nullable=False),
        Column("date_of_birth", Date, nullable=False),
        Column("gender", String(20), nullable=False),
        PrimaryKeyConstraint("id", name="patients_pkey"),
    )
    Table(  # 001
        "patient_identifiers",
        metadata,
        _id(),
        Column("patient_id", Integer, nullable=False),
        Column("system", String(255), nullable=False),
        Column("value", String(100), nullable=False),
        PrimaryKeyConstraint("id", name="patient_identifiers_pkey"),
        ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name="fk_patient_identifiers_patient",
            ondelete="CASCADE",
        ),
        UniqueConstraint("system", "value", name="unique_patient_identifier"),
    )
    hl7_digest = []
    if reached >= REVISIONS.index(DIGEST_REVISION):
        # Revision 0004 onwards: NULL for messages recorded before it.
        hl7_digest = [
            Column("payload_sha256", Text),
            CheckConstraint(
                "payload_sha256 ~ '^[0-9a-f]{64}$'", name="hl7_messages_payload_sha256_format"
            ),
        ]
    Table(  # 002
        "hl7_messages",
        metadata,
        _id(BigInteger),
        Column("sending_application", Text, nullable=False),
        Column("sending_facility", Text, nullable=False),
        Column("message_control_id", Text, nullable=False),
        Column("message_type", Text, nullable=False),
        Column("status", Text, nullable=False, server_default=text("'processed'")),
        Column(
            "received_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")
        ),
        PrimaryKeyConstraint("id", name="hl7_messages_pkey"),
        UniqueConstraint(
            "sending_application",
            "sending_facility",
            "message_control_id",
            name="uq_hl7_message_source_control",
        ),
        CheckConstraint("status IN ('processed', 'failed')", name="chk_hl7_message_status"),
        *hl7_digest,
    )
    Table(  # 003
        "providers",
        metadata,
        _id(),
        Column("first_name", String(100), nullable=False),
        Column("last_name", String(100), nullable=False),
        Column("specialty", String(150), nullable=False),
        Column("email", String(255)),
        Column("phone", String(30)),
        Column("created_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        PrimaryKeyConstraint("id", name="providers_pkey"),
        UniqueConstraint("email", name="providers_email_key"),
        CheckConstraint("LENGTH(TRIM(first_name)) > 0", name="providers_first_name_not_blank"),
        CheckConstraint("LENGTH(TRIM(last_name)) > 0", name="providers_last_name_not_blank"),
        CheckConstraint("LENGTH(TRIM(specialty)) > 0", name="providers_specialty_not_blank"),
    )
    appointment_version = []
    if reached >= REVISIONS.index(APPOINTMENT_REVISION):
        # Revision 0003 onwards: incremented by every write that changes the row.
        appointment_version = [
            Column("version", Integer, nullable=False, server_default=text("1")),
            CheckConstraint("version >= 1", name="appointments_version_positive"),
        ]
    appointments = Table(  # 004, 005
        "appointments",
        metadata,
        _id(),
        Column("patient_id", Integer, nullable=False),
        Column("provider_id", Integer, nullable=False),
        Column("starts_at", TIMESTAMPTZ, nullable=False),
        Column("ends_at", TIMESTAMPTZ, nullable=False),
        Column("status", String(20), nullable=False, server_default=text("'scheduled'")),
        Column("reason", String(500)),
        Column("created_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        *appointment_version,
        PrimaryKeyConstraint("id", name="appointments_pkey"),
        ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name="appointments_patient_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name="appointments_provider_id_fkey",
            ondelete="RESTRICT",
        ),
        CheckConstraint("ends_at > starts_at", name="appointments_valid_time"),
        CheckConstraint(
            "status IN ('scheduled', 'completed', 'cancelled')", name="appointments_valid_status"
        ),
        Index("idx_appointments_patient_id", "patient_id"),
        Index("idx_appointments_provider_id", "provider_id"),
        Index("idx_appointments_starts_at", "starts_at"),
    )
    c = appointments.c
    appointments.append_constraint(
        ExcludeConstraint(
            (c.provider_id, "="),
            (func.tstzrange(c.starts_at, c.ends_at, literal_column("'[)'")), "&&"),
            name="appointments_no_provider_overlap",
            using="gist",
            where=text("status = 'scheduled'"),
        )
    )
    users_columns_and_constraints = []
    if reached >= REVISIONS.index(CREDENTIALS_REVISION):
        # Revision 0002 onwards: incremented on credential and account-state changes.
        users_columns_and_constraints = [
            Column("credentials_version", Integer, nullable=False, server_default=text("1")),
            CheckConstraint("credentials_version >= 1", name="users_credentials_version_positive"),
        ]
    Table(  # 006
        "users",
        metadata,
        _id(),
        Column("username", String(50), nullable=False),
        Column("email", String(255), nullable=False),
        Column("password_hash", Text, nullable=False),
        Column("role", String(30), nullable=False, server_default=text("'viewer'")),
        Column("is_active", Boolean, nullable=False, server_default=text("TRUE")),
        Column("created_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        *users_columns_and_constraints,
        PrimaryKeyConstraint("id", name="users_pkey"),
        UniqueConstraint("username", name="users_username_key"),
        UniqueConstraint("email", name="users_email_key"),
        CheckConstraint("LENGTH(TRIM(username)) > 0", name="users_username_not_blank"),
        CheckConstraint("LENGTH(TRIM(email)) > 0", name="users_email_not_blank"),
        CheckConstraint(
            "role IN ('admin', 'clinician', 'scheduler', 'viewer')", name="users_valid_role"
        ),
        Index("idx_users_role", "role"),
    )
    Table(  # 007
        "audit_logs",
        metadata,
        _id(BigInteger),
        Column("user_id", Integer),
        Column("action", String(100), nullable=False),
        Column("resource_type", String(100), nullable=False),
        Column("resource_id", String(100)),
        Column("outcome", String(20), nullable=False),
        Column("details", JSONB),
        Column("created_at", TIMESTAMPTZ, nullable=False, server_default=text("NOW()")),
        PrimaryKeyConstraint("id", name="audit_logs_pkey"),
        ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="audit_logs_user_id_fkey", ondelete="SET NULL"
        ),
        CheckConstraint("outcome IN ('success', 'failure')", name="audit_logs_outcome_check"),
    )
    if reached >= REVISIONS.index(IDENTITY_REVISION):
        _identity_tables(metadata)
    if reached >= REVISIONS.index(STORE_REVISION):
        _message_store_tables(metadata)
    if reached >= REVISIONS.index(CREDENTIAL_REVISION):
        _credential_tables(metadata)
    if reached >= REVISIONS.index(PAYLOAD_REVISION):
        _payload_tables(metadata)
    if reached >= REVISIONS.index(HEAD_REVISION):
        _event_order_tables(metadata)
    return metadata


def _identity_tables(metadata: MetaData) -> None:
    """Revision 0005: namespaces, trusted HL7 interfaces and reconciliation history."""

    def created_at() -> Column:
        return Column(
            "created_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")
        )

    Table(
        "identifier_namespaces",
        metadata,
        _id(),
        Column("code", String(63), nullable=False),
        Column("system", String(255), nullable=False),
        Column("legacy_review_note", String(500)),
        Column("legacy_reviewed_through", BigInteger),
        created_at(),
        PrimaryKeyConstraint("id", name="identifier_namespaces_pkey"),
        UniqueConstraint("code", name="uq_identifier_namespaces_code"),
        UniqueConstraint("system", name="uq_identifier_namespaces_system"),
        CheckConstraint("code ~ '^[a-z0-9][a-z0-9_-]*$'", name="identifier_namespaces_code"),
        CheckConstraint(
            f"system <> '{UNSCOPED_MRN_SYSTEM}' AND system ~ '^[a-z][a-z0-9+.-]*:'",
            name="identifier_namespaces_system_scoped",
        ),
        CheckConstraint(
            "(legacy_review_note IS NULL) = (legacy_reviewed_through IS NULL)",
            name="identifier_namespaces_legacy_review",
        ),
    )
    Table(
        "hl7_interfaces",
        metadata,
        _id(),
        Column("sending_application", String(227), nullable=False),
        Column("sending_facility", String(227), nullable=False),
        Column("user_id", Integer, nullable=False),
        Column("namespace_id", Integer, nullable=False),
        Column("assigning_authority", String(227)),
        Column("allow_missing_authority", Boolean, nullable=False, server_default=text("FALSE")),
        Column("is_active", Boolean, nullable=False, server_default=text("TRUE")),
        created_at(),
        PrimaryKeyConstraint("id", name="hl7_interfaces_pkey"),
        UniqueConstraint(
            "sending_application", "sending_facility", name="uq_hl7_interfaces_sender"
        ),
        ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="hl7_interfaces_user_id_fkey", ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["namespace_id"],
            ["identifier_namespaces.id"],
            name="hl7_interfaces_namespace_id_fkey",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "assigning_authority IS NOT NULL OR allow_missing_authority",
            name="hl7_interfaces_authority_rule",
        ),
    )
    Table(
        "identity_reconciliations",
        metadata,
        _id(),
        Column("identifier_id", Integer, nullable=False),
        Column("patient_id", Integer, nullable=False),
        Column("previous_value", String(100), nullable=False),
        Column("new_value", String(100), nullable=False),
        Column("previous_system", String(255), nullable=False),
        Column("new_system", String(255), nullable=False),
        Column("actor_user_id", Integer, nullable=False),
        Column("reason", String(500), nullable=False),
        created_at(),
        PrimaryKeyConstraint("id", name="identity_reconciliations_pkey"),
        CheckConstraint("length(trim(reason)) >= 10", name="identity_reconciliations_reason"),
        CheckConstraint(
            "previous_system <> new_system OR previous_value <> new_value",
            name="identity_reconciliations_changes_identifier",
        ),
    )


def _message_store_tables(metadata: MetaData) -> None:
    """Revision 0006: the inbound message store."""

    def now(name: str) -> Column:
        return Column(name, TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    def bounded(name: str, length: int) -> Column:
        return Column(name, String(length), nullable=False, server_default=text("''"))

    Table(
        "hl7_inbound_messages",
        metadata,
        _id(BigInteger),
        Column("correlation_id", Uuid, nullable=False),
        Column("user_id", Integer, nullable=False),
        Column("interface_id", Integer),
        bounded("sending_application", 227),
        bounded("sending_facility", 227),
        bounded("message_control_id", 199),
        bounded("message_type", 10),
        Column("payload_sha256", Text, nullable=False),
        Column("payload_bytes", Integer, nullable=False),
        Column("status", String(20), nullable=False, server_default=text("'received'")),
        Column("error_code", String(40)),
        Column("attempt_count", Integer, nullable=False, server_default=text("1")),
        now("first_received_at"),
        now("last_received_at"),
        PrimaryKeyConstraint("id", name="hl7_inbound_messages_pkey"),
        UniqueConstraint(
            "user_id",
            "sending_application",
            "sending_facility",
            "message_control_id",
            "payload_sha256",
            name="uq_hl7_inbound_messages_identity",
        ),
        CheckConstraint(
            "status IN ('received', 'processed', 'rejected', 'quarantined', 'failed')",
            name="hl7_inbound_messages_status",
        ),
        CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'", name="hl7_inbound_messages_digest_format"
        ),
        Index("idx_hl7_inbound_messages_status", "status", "id"),
        Index("idx_hl7_inbound_messages_last_received", "last_received_at"),
    )
    Table(
        "hl7_inbound_attempts",
        metadata,
        _id(BigInteger),
        Column("message_id", BigInteger, nullable=False),
        Column("outcome", String(20), nullable=False),
        Column("error_code", String(40)),
        now("attempted_at"),
        PrimaryKeyConstraint("id", name="hl7_inbound_attempts_pkey"),
        ForeignKeyConstraint(
            ["message_id"],
            ["hl7_inbound_messages.id"],
            name="hl7_inbound_attempts_message_id_fkey",
            ondelete="CASCADE",
        ),
        Index("idx_hl7_inbound_attempts_message", "message_id"),
    )


def _credential_tables(metadata: MetaData) -> None:
    """Revision 0007: interface credentials."""
    metadata.tables["hl7_interfaces"].append_column(
        Column("requires_credential", Boolean, nullable=False, server_default=text("FALSE"))
    )
    Table(
        "hl7_interface_credentials",
        metadata,
        _id(),
        Column("interface_id", Integer, nullable=False),
        Column("key_id", String(16), nullable=False),
        Column("secret_sha256", Text, nullable=False),
        Column("created_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        Column("expires_at", TIMESTAMPTZ, nullable=False),
        Column("revoked_at", TIMESTAMPTZ),
        PrimaryKeyConstraint("id", name="hl7_interface_credentials_pkey"),
        UniqueConstraint("key_id", name="uq_hl7_interface_credentials_key_id"),
        CheckConstraint(
            "secret_sha256 ~ '^[0-9a-f]{64}$'", name="hl7_interface_credentials_digest_format"
        ),
        ForeignKeyConstraint(
            ["interface_id"],
            ["hl7_interfaces.id"],
            name="hl7_interface_credentials_interface_id_fkey",
            ondelete="RESTRICT",
        ),
    )


def _payload_tables(metadata: MetaData) -> None:
    """Revision 0008: message payloads, apart from their metadata."""
    Table(
        "hl7_inbound_payloads",
        metadata,
        Column("message_id", BigInteger, autoincrement=False, nullable=False),
        Column("user_id", Integer, nullable=False),
        Column("body", LargeBinary, nullable=False),
        # What the payload counts toward the storage limits.
        Column("size_bytes", Integer, nullable=False),
        Column("stored_at", TIMESTAMPTZ, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        # Both periods are fixed at receipt; expires_at is whichever the status calls for.
        Column("accepted_until", TIMESTAMPTZ, nullable=False),
        Column("rejected_until", TIMESTAMPTZ, nullable=False),
        Column("expires_at", TIMESTAMPTZ, nullable=False),
        PrimaryKeyConstraint("message_id", name="hl7_inbound_payloads_pkey"),
        ForeignKeyConstraint(
            ["message_id"],
            ["hl7_inbound_messages.id"],
            name="hl7_inbound_payloads_message_id_fkey",
            ondelete="CASCADE",
        ),
        Index("ix_hl7_inbound_payloads_expires_at", "expires_at"),
    )


def _event_order_tables(metadata: MetaData) -> None:
    """Revision 0009: the newest message time applied, per interface and patient."""
    metadata.tables["hl7_interfaces"].append_column(
        Column("ordered_updates", Boolean, nullable=False, server_default=text("FALSE"))
    )
    # MSH-7 of the first delivery: a sender that rebuilds a message cannot make it newer.
    metadata.tables["hl7_inbound_messages"].append_column(Column("first_message_time", String(24)))
    Table(
        "hl7_event_watermarks",
        metadata,
        Column("interface_id", Integer, autoincrement=False, nullable=False),
        Column("patient_id", Integer, autoincrement=False, nullable=False),
        Column("message_time", TIMESTAMPTZ, nullable=False),
        PrimaryKeyConstraint("interface_id", "patient_id", name="hl7_event_watermarks_pkey"),
        ForeignKeyConstraint(
            ["interface_id"],
            ["hl7_interfaces.id"],
            name="hl7_event_watermarks_interface_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name="hl7_event_watermarks_patient_id_fkey",
            ondelete="CASCADE",
        ),
    )


# The historical baseline (what migrate.py and revision 0001 build), and the current schema.
metadata = build_metadata(BASELINE_REVISION)
credentials_metadata = build_metadata(CREDENTIALS_REVISION)  # the schema at revision 0002
appointment_metadata = build_metadata(APPOINTMENT_REVISION)  # the schema at revision 0003
digest_metadata = build_metadata(DIGEST_REVISION)  # the schema at revision 0004
identity_metadata = build_metadata(IDENTITY_REVISION)  # the schema at revision 0005
store_metadata = build_metadata(STORE_REVISION)  # the schema at revision 0006
credential_metadata = build_metadata(CREDENTIAL_REVISION)  # the schema at revision 0007
payload_metadata = build_metadata(PAYLOAD_REVISION)  # the schema at revision 0008
head_metadata = build_metadata(HEAD_REVISION)
