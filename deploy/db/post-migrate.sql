-- Run after every migration, as the migrator role (or superuser), with psql variable app_role set.
-- The schema version record is read-only to the application.
\set ON_ERROR_STOP on
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM :"app_role";
-- Identifier reconciliation history is append-only to the application.
REVOKE UPDATE, DELETE, TRUNCATE ON identity_reconciliations FROM :"app_role";
-- A revoked or expired interface credential stays on record.
REVOKE UPDATE, DELETE, TRUNCATE ON hl7_interface_credentials FROM :"app_role";
GRANT UPDATE (revoked_at) ON hl7_interface_credentials TO :"app_role";
