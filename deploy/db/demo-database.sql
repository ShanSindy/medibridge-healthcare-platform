-- The synthetic demonstration database, with the same ownership and privileges roles.sql gives the
-- main one. Run as the PostgreSQL superuser; the two roles already exist. Safe to run again.
\set ON_ERROR_STOP on

SELECT 'CREATE DATABASE medibridge_synth OWNER medibridge_migrator'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'medibridge_synth')
\gexec

REVOKE ALL ON DATABASE medibridge_synth FROM PUBLIC;
GRANT CONNECT ON DATABASE medibridge_synth TO medibridge_migrator, medibridge_app;

\connect medibridge_synth

ALTER SCHEMA public OWNER TO medibridge_migrator;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO medibridge_app;
ALTER DEFAULT PRIVILEGES FOR ROLE medibridge_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO medibridge_app;
ALTER DEFAULT PRIVILEGES FOR ROLE medibridge_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO medibridge_app;
