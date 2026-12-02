-- Step 2 of 2: table-level grants. Run as lab_migrator (or a superuser) AFTER the Alembic
-- migrations (task 1.3) have created the tables and app.purge_inactive_sessions().
-- Idempotent: safe to re-run after every migration (the release job does this).
-- Statements that reference objects from migrations fail loudly if the migrations did not run.

\set ON_ERROR_STOP on

-- Learner SQL and the reference computation: SELECT on exactly the four Case tables.
REVOKE ALL ON ALL TABLES IN SCHEMA case_data FROM PUBLIC, lab_app, lab_learner_ro, lab_reference_ro, lab_maintenance;
GRANT SELECT ON case_data.customers, case_data.orders, case_data.order_items, case_data.refunds
      TO lab_learner_ro, lab_reference_ro;

-- Application persistence: append-only. SELECT + INSERT on every app table, no DELETE anywhere.
REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC, lab_learner_ro, lab_reference_ro, lab_maintenance;
REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA app FROM lab_app;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA app TO lab_app;
-- The only mutable column in the app schema.
GRANT UPDATE (last_active_at) ON app.sessions TO lab_app;

-- Retention purge: EXECUTE on the SECURITY DEFINER function only, no table privileges.
REVOKE ALL ON FUNCTION app.purge_inactive_sessions(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.purge_inactive_sessions(timestamptz) TO lab_maintenance;
