-- 120_documents_soft_delete_policy.sql
--
-- Deleting a document from the panel was rejected as
--   42501: new row violates row-level security policy "tenant_read_not_deleted"
-- for table "documents".
--
-- The policy is RESTRICTIVE and PostgreSQL re-evaluates its USING clause against
-- the UPDATEd row: as soon as deleted_at is set, the new row no longer satisfies
-- `deleted_at IS NULL` and the write fails. A permissive companion policy cannot
-- help, because restrictive policies are ANDed.
--
-- Same situation as app.clients / app.properties in migration 109, and the same
-- remedy: every read path in backend/application/document_service.py already
-- filters `deleted_at IS NULL` explicitly, and tenant isolation is carried by
-- tenant_isolation_allow / tenant_isolation_hard, so the read policy is dropped
-- for this table only.
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f backend/migrations/ddl/120_documents_soft_delete_policy.sql
--
-- Idempotent: DROP POLICY IF EXISTS; the verification block only reads.

DROP POLICY IF EXISTS tenant_read_not_deleted ON app.documents;

DO $$
DECLARE
    left_policies int;
BEGIN
    SELECT count(*) INTO left_policies
      FROM pg_policies
     WHERE policyname = 'tenant_read_not_deleted'
       AND schemaname = 'app'
       AND tablename = 'documents';

    IF left_policies <> 0 THEN
        RAISE EXCEPTION '120: soft-delete read policy still present on app.documents';
    END IF;

    RAISE NOTICE '120: soft-delete read policy removed from app.documents';
END
$$;
