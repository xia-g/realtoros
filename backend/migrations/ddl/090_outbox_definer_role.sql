-- 090_outbox_definer_role.sql
--
-- Cluster-level role provisioning for the transactional outbox publisher.
-- Run ONCE per cluster as a role with CREATEROLE (postgres), OUTSIDE the
-- Alembic baseline: roles are cluster objects, not schema objects, and the
-- baseline must stay applicable by a plain schema owner.
--
--   sudo -u postgres psql -d realtoros -f backend/migrations/ddl/090_outbox_definer_role.sql
--
-- WHY BYPASSRLS: outbox.outbox_events has FORCE ROW LEVEL SECURITY plus the
-- RESTRICTIVE policy tenant_isolation_hard, which binds the table owner too.
-- The publisher (outbox.claim_batch / outbox.mark_published, SECURITY DEFINER)
-- must read and update events of ALL tenants. Owned by a NOBYPASSRLS role those
-- functions return zero rows and every event stays PENDING forever.
--
-- This role cannot log in and holds no table privileges of its own; it exists
-- only to own the two DEFINER functions, so the blast radius is exactly those
-- two functions. Request-path roles stay NOBYPASSRLS and tenant-isolated.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_definer') THEN
        CREATE ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS;
    ELSE
        ALTER ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS;
    END IF;
END;
$$;

-- Ownership transfer is applied by the baseline too, but re-stating it here
-- makes this file sufficient on an already-bootstrapped database.
ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer;
ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) OWNER TO outbox_definer;

-- Owning a DEFINER function is not enough: the body runs with the definer's
-- privileges, so it needs USAGE on the schema and the DML rights it performs.
-- Minimum set for the two functions above (claim + status transition).
GRANT USAGE ON SCHEMA outbox TO outbox_definer;
GRANT SELECT, UPDATE ON outbox.outbox_events TO outbox_definer;
