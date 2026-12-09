-- Least-privilege database roles for the local deployment. Run once, as the PostgreSQL superuser,
-- against an empty cluster or database, with these psql variables set:
--   dbname, migrator_role, app_role, migrator_pw, app_pw
-- Example (the container init script does this from secret files):
--   psql -v dbname=medibridge -v migrator_role=medibridge_migrator -v app_role=medibridge_app \
--        -v migrator_pw=... -v app_pw=... -f deploy/db/roles.sql
--
-- The migrator owns the schema and runs Alembic. The application role can read and write rows
-- but cannot create, alter or drop anything, and cannot change the schema version record.
\set ON_ERROR_STOP on

CREATE ROLE :"migrator_role" LOGIN PASSWORD :'migrator_pw'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE :"app_role" LOGIN PASSWORD :'app_pw'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

REVOKE ALL ON DATABASE :"dbname" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"dbname" TO :"migrator_role", :"app_role";
ALTER DATABASE :"dbname" OWNER TO :"migrator_role";

\connect :"dbname"

ALTER SCHEMA public OWNER TO :"migrator_role";
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"app_role";

-- Objects the migrator creates later are readable and writable by the application role.
ALTER DEFAULT PRIVILEGES FOR ROLE :"migrator_role" IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migrator_role" IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO :"app_role";
