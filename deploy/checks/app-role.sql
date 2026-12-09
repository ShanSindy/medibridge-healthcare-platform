-- First-run check (docs/deployment/first-run-verification.md, step 7). Run as medibridge_app against the
-- medibridge database. It changes nothing: every statement either reads or is expected to be refused.
-- psql keeps going after an error, so each ERROR line below is the expected result of the statement above it.

\echo == identity (expect medibridge_app / medibridge)
select current_user, current_database();

\echo == attributes (expect f f f f: not superuser, no createdb, no createrole, no bypassrls)
select rolsuper, rolcreatedb, rolcreaterole, rolbypassrls from pg_roles where rolname = current_user;

\echo == privileges on a data table (expect t t t t, then f for truncate)
select has_table_privilege(current_user, 'patients', 'SELECT') as sel,
       has_table_privilege(current_user, 'patients', 'INSERT') as ins,
       has_table_privilege(current_user, 'patients', 'UPDATE') as upd,
       has_table_privilege(current_user, 'patients', 'DELETE') as del;
select has_table_privilege(current_user, 'patients', 'TRUNCATE') as truncate_allowed;

\echo == the schema version record is read-only (expect t, f, f, f)
select has_table_privilege(current_user, 'alembic_version', 'SELECT') as sel,
       has_table_privilege(current_user, 'alembic_version', 'INSERT') as ins,
       has_table_privilege(current_user, 'alembic_version', 'UPDATE') as upd,
       has_table_privilege(current_user, 'alembic_version', 'DELETE') as del;

\echo == the following five statements must each fail with ERROR
create table zz_first_run_probe (i integer);
alter table patients add column zz_probe integer;
drop table patients;
truncate patients;
create role zz_first_run_probe_role;
\echo == end of checks
