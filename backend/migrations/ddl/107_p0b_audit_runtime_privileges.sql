-- 107_p0b_audit_runtime_privileges.sql
--
-- WI_AUDIT_RUNTIME_PRIVILEGES.md: the runtime role may read and append audit
-- records and must never update, delete or truncate them.
--
-- Why this file exists: with FORCE RLS and no UPDATE policy an UPDATE simply
-- matches zero rows — it succeeds, the row trigger never fires, and nothing
-- fails. Immutability therefore has to hold at the privilege level, and a
-- database that was initialised before the matrix was narrowed keeps the old
-- grants until they are revoked here.
--
-- This file only narrows: it REVOKEs and never GRANTs (DEC-BLK-SETTINGS-GRANTS).
-- The positive set (SELECT, INSERT) is declared and applied by
-- `backend/scripts/init_runtime_privileges.py`, which runs in the same chain.
--
-- Role name is a psql variable, like 090-101:
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -v runtime_role="<runtime>_rls" \
--        -f backend/migrations/ddl/107_p0b_audit_runtime_privileges.sql
--
-- Idempotent: REVOKE of an absent privilege is a no-op, and the verification
-- block is read-only, so a second run reports the same result and changes
-- nothing.

\if :{?runtime_role}
\else
\set runtime_role ''
\endif

SELECT set_config('p0b.runtime_role', :'runtime_role', true);

DO $audit_privileges$
DECLARE
    v_role       text := current_setting('p0b.runtime_role', true);
    v_parent     regclass := to_regclass('audit.audit_records');
    v_rel        regclass;
    v_privilege  text;
    v_grantor    text;
    v_checked    integer := 0;
BEGIN
    IF v_role IS NULL OR v_role = '' THEN
        RAISE EXCEPTION '107 STOP: runtime_role is not set';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) THEN
        RAISE EXCEPTION '107 STOP: role % does not exist', v_role;
    END IF;

    IF v_parent IS NULL THEN
        RAISE EXCEPTION '107 STOP: audit.audit_records is absent';
    END IF;

    -- Parent and every existing partition: a partition carries its own ACL,
    -- privileges on the parent are not inherited.
    FOR v_rel IN
        SELECT c.oid::regclass
        FROM pg_class c
        WHERE c.oid = v_parent
        UNION
        SELECT i.inhrelid::regclass
        FROM pg_inherits i
        WHERE i.inhparent = v_parent
        ORDER BY 1
    LOOP
        EXECUTE format(
            'REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON TABLE %s FROM %I',
            v_rel, v_role
        );
        v_checked := v_checked + 1;
    END LOOP;

    -- A global default ACL (ALTER DEFAULT PRIVILEGES ... without IN SCHEMA)
    -- also applies to future tables of schema audit, and no IN SCHEMA REVOKE
    -- cancels it. Removing it here would silently strip the same privileges
    -- from every other schema of that grantor, so this is a stop condition
    -- with the exact repair command instead of a guess.
    FOR v_grantor, v_privilege IN
        SELECT DISTINCT pg_get_userbyid(d.defaclrole), a.privilege_type
        FROM pg_default_acl d
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
        WHERE d.defaclnamespace = 0
          AND d.defaclobjtype = 'r'
          AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = v_role)
          AND a.privilege_type IN ('UPDATE', 'DELETE', 'TRUNCATE')
    LOOP
        RAISE EXCEPTION '%', format(
            '107 STOP: global default ACL of grantor %I grants %s to %I on new tables. '
            'Repair: ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE %s ON TABLES FROM %I; '
            'then re-grant it per schema where it is expected.',
            v_grantor, v_privilege, v_role, v_grantor, v_privilege, v_role);
    END LOOP;

    -- Future tables of the schema must not start with UPDATE/DELETE either.
    -- Default ACLs belong to their grantor role, so every grantor is handled:
    -- a bare REVOKE only edits the defaults of the role running the migration.
    FOR v_grantor IN
        SELECT DISTINCT r.rolname
        FROM pg_default_acl d
        JOIN pg_roles r ON r.oid = d.defaclrole
        WHERE d.defaclnamespace = 'audit'::regnamespace
          AND d.defaclobjtype = 'r'
        UNION
        SELECT current_user
    LOOP
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA audit '
            'REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM %I',
            v_grantor, v_role
        );
    END LOOP;

    -- Verification after REVOKE. Extra privileges are fatal, not a warning:
    -- that is exactly how this defect survived until now.
    FOR v_rel IN
        SELECT c.oid::regclass
        FROM pg_class c
        WHERE c.oid = v_parent
        UNION
        SELECT i.inhrelid::regclass
        FROM pg_inherits i
        WHERE i.inhparent = v_parent
        ORDER BY 1
    LOOP
        FOREACH v_privilege IN ARRAY ARRAY['UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']
        LOOP
            IF has_table_privilege(v_role, v_rel, v_privilege) THEN
                RAISE EXCEPTION
                    '107 STOP: % still holds % on %',
                    v_role, v_privilege, v_rel;
            END IF;
        END LOOP;
    END LOOP;

    FOREACH v_privilege IN ARRAY ARRAY['UPDATE', 'DELETE', 'TRUNCATE']
    LOOP
        IF EXISTS (
            SELECT 1
            FROM pg_default_acl d
            CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
            WHERE d.defaclobjtype = 'r'
              AND (d.defaclnamespace = 'audit'::regnamespace OR d.defaclnamespace = 0)
              AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = v_role)
              AND a.privilege_type = v_privilege
        ) THEN
            RAISE EXCEPTION
                '107 STOP: audit or global default ACL still grants % to %',
                v_privilege, v_role;
        END IF;
    END LOOP;

    RAISE NOTICE '107 OK: % audit relation(s) checked, role % holds no UPDATE/DELETE/TRUNCATE; schema-specific and global default ACLs clean',
        v_checked, v_role;
END
$audit_privileges$;

COMMENT ON TABLE audit.audit_records IS
    'Append-only. Runtime role: SELECT, INSERT only (WI_AUDIT_RUNTIME_PRIVILEGES.md, migration 107).';
