-- Step 1 of 2: roles, schemas, database-level revokes, default privileges.
-- Run ONCE per database, as a superuser (or a role with CREATEROLE + database ownership),
-- BEFORE the Alembic migrations (task 1.3). Idempotent: safe to re-run.
--
-- Passwords are never in this file. Supply them as psql variables from the environment:
--   psql "$ADMIN_URL" -v ON_ERROR_STOP=1 \
--     -v migrator_pw="$LAB_MIGRATOR_PASSWORD" -v app_pw="$LAB_APP_PASSWORD" \
--     -v learner_pw="$LAB_LEARNER_RO_PASSWORD" -v reference_pw="$LAB_REFERENCE_RO_PASSWORD" \
--     -v maintenance_pw="$LAB_MAINTENANCE_PASSWORD" -f db/bootstrap/01_roles.sql
-- (or use db/bootstrap/apply.sh). Role passwords are the ones embedded in the DB_URL_* settings.

\set ON_ERROR_STOP on

-- ---- Roles (create if missing, then always (re)set attributes and password) ----
SELECT format('CREATE ROLE %I LOGIN', r)
FROM (VALUES ('lab_migrator'), ('lab_app'), ('lab_learner_ro'),
             ('lab_reference_ro'), ('lab_maintenance')) AS t(r)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = t.r)
\gexec

ALTER ROLE lab_migrator    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'migrator_pw';
ALTER ROLE lab_app         LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_pw';
ALTER ROLE lab_learner_ro  LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'learner_pw';
ALTER ROLE lab_reference_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'reference_pw';
ALTER ROLE lab_maintenance LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'maintenance_pw';

-- Learner role: pinned search_path, read-only by default, connection limit below pool size.
ALTER ROLE lab_learner_ro CONNECTION LIMIT 10;
ALTER ROLE lab_learner_ro SET search_path = case_data;
ALTER ROLE lab_learner_ro SET default_transaction_read_only = on;
-- The reference role is also read-only by default and pinned.
ALTER ROLE lab_reference_ro SET search_path = case_data;
ALTER ROLE lab_reference_ro SET default_transaction_read_only = on;
ALTER ROLE lab_app SET search_path = app;
ALTER ROLE lab_maintenance SET search_path = pg_catalog;

-- ---- Database / public schema lockdown ----
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO lab_migrator, lab_app, lab_learner_ro, lab_reference_ro, lab_maintenance',
              current_database()) \gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Risky time-delay functions are not executable by PUBLIC (defence in depth beside the Validator).
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_sleep(double precision) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_sleep_for(interval) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_sleep_until(timestamp with time zone) FROM PUBLIC;

-- ---- Schemas owned by lab_migrator ----
CREATE SCHEMA IF NOT EXISTS case_data AUTHORIZATION lab_migrator;
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION lab_migrator;
REVOKE ALL ON SCHEMA case_data, app FROM PUBLIC;

GRANT USAGE ON SCHEMA case_data TO lab_learner_ro, lab_reference_ro;
GRANT USAGE ON SCHEMA app TO lab_app, lab_maintenance;

-- ---- Default privileges for objects lab_migrator creates later ----
-- PUBLIC gets nothing on new tables or functions.
ALTER DEFAULT PRIVILEGES FOR ROLE lab_migrator REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE lab_migrator REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
-- New app tables are append-only for lab_app: SELECT and INSERT, never UPDATE or DELETE.
-- (The single UPDATE (last_active_at) column grant is applied by 02_grants.sql.)
-- case_data deliberately has NO default privileges: learner/reference access is granted
-- table by table in 02_grants.sql so no future table is readable by learner SQL implicitly.
ALTER DEFAULT PRIVILEGES FOR ROLE lab_migrator IN SCHEMA app GRANT SELECT, INSERT ON TABLES TO lab_app;
