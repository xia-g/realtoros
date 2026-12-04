-- 096_knowledge_revisions_runtime_grants.sql
--
-- Runtime privileges for public.knowledge_revisions (migration 096), kept in a
-- separate, separately approved file: the DDL only creates the table, so the
-- runtime role never gains ownership or DDL rights.
--
-- Granted: USAGE on the schema, SELECT/INSERT on the table.
-- Not granted, and explicitly revoked: UPDATE, DELETE, TRUNCATE, REFERENCES,
-- TRIGGER, schema CREATE, ownership.
--
-- The contract is strictly append-only: a revision is written once and never
-- changed. Rewriting an existing revision is INSERT ... ON CONFLICT DO NOTHING
-- followed by a content comparison in the repository, which raises
-- KnowledgeRevisionConflictError on a mismatch. FORCE RLS narrows every
-- statement to the session's tenant.
--
-- Role name is passed as a psql variable so the same file works for any
-- runtime role (the account's `<app>_rls`):
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 \
--        -v runtime_role="<runtime>_rls" \
--        -f backend/migrations/ddl/096_knowledge_revisions_runtime_grants.sql
--
-- Idempotent: GRANT is a no-op when the privilege already exists, and the
-- REVOKE restores the contract if an environment grant set ran before it.
BEGIN;

GRANT USAGE ON SCHEMA public TO :"runtime_role";
GRANT SELECT, INSERT ON public.knowledge_revisions TO :"runtime_role";

-- Enforce the append-only contract even if a broader environment grant set
-- (ALL TABLES: SELECT/INSERT/UPDATE/DELETE) ran before this file.
REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON public.knowledge_revisions FROM :"runtime_role";

COMMIT;
