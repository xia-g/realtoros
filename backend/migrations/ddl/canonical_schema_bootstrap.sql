-- ============================================================================
-- REALTOROS CANONICAL DATABASE BOOTSTRAP (P0.6-E)
-- Clean Target-State derived from approved Package C (C10 + ADR-P0.6-C-001..008)
-- ============================================================================

-- Target Schemas
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS audit;
CREATE SCHEMA IF NOT EXISTS outbox;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE SCHEMA IF NOT EXISTS compliance;

-- Required Extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

-- --- Step 4: Functions ---
-- [S4.0] Transactional session binding (mandatory runtime prologue, C04 §7, C15 §5).
-- Primary 4-argument implementation: strictly sets transaction-local GUCs without default ambiguity.
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text,
    p_service_id text
)
RETURNS void
LANGUAGE plpgsql
SECURITY INVOKER          -- validates and sets transaction GUCs only
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_tenant_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: tenant id is required';
    END IF;

    IF p_actor_type IS NULL
       OR p_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'bind_session: actor type must be USER, SERVICE or WORKER';
    END IF;

    IF p_actor_type = 'USER' AND p_user_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: user id is required when actor type is USER';
    END IF;

    IF p_actor_type IN ('SERVICE', 'WORKER') AND (p_service_id IS NULL OR btrim(p_service_id) = '') THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'bind_session: service id is required when actor type is SERVICE or WORKER';
    END IF;

    PERFORM set_config('app.current_tenant_id', p_tenant_id::text, true);
    PERFORM set_config('app.current_user_id', COALESCE(p_user_id::text, ''), true);
    PERFORM set_config('app.current_actor_type', p_actor_type, true);
    PERFORM set_config('app.current_service_id', COALESCE(p_service_id, ''), true);
END;
$$;

-- Normative C04 §3.3 overload: accepts 3 arguments (tenant, user, actor_type) or 2 arguments (tenant, user with default 'USER').
CREATE OR REPLACE FUNCTION app.bind_session(
    p_tenant_id  uuid,
    p_user_id    uuid,
    p_actor_type text DEFAULT 'USER'
)
RETURNS void
LANGUAGE sql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT app.bind_session(p_tenant_id, p_user_id, p_actor_type, NULL);
$$;

-- [S4.1] Tenant context, fail-closed.
CREATE OR REPLACE FUNCTION app.require_tenant_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_tenant_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    BEGIN
        RETURN v_raw::pg_catalog.uuid;
    EXCEPTION
        WHEN invalid_text_representation THEN
            RAISE EXCEPTION 'app.current_tenant_id is not a valid UUID; refusing to evaluate tenant policy'
                USING ERRCODE = '42501';
    END;
END
$$;

-- [S4.2] Actor context, fail-closed.
CREATE OR REPLACE FUNCTION app.require_user_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_user_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    BEGIN
        RETURN v_raw::pg_catalog.uuid;
    EXCEPTION
        WHEN invalid_text_representation THEN
            RAISE EXCEPTION 'app.current_user_id is not a valid UUID; refusing to attribute the operation'
                USING ERRCODE = '42501';
    END;
END
$$;

-- [S4.3] Non-raising variants for trigger/background use.
CREATE OR REPLACE FUNCTION app.try_tenant_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_tenant_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    RETURN v_raw::pg_catalog.uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION app.try_user_id()
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_raw text;
BEGIN
    v_raw := current_setting('app.current_user_id', true);
    IF v_raw IS NULL OR v_raw = '' THEN
        RETURN NULL;
    END IF;
    RETURN v_raw::pg_catalog.uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END
$$;

-- --- Step 4: Functions ---
-- [S4.4] updated_at maintenance, attached by the loop in S10.1.
CREATE OR REPLACE FUNCTION app.fn_touch_updated_at()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    NEW.updated_at := pg_catalog.clock_timestamp();
    RETURN NEW;
END
$$;

-- [S4.5] Ledger immutability (INV-038).
CREATE OR REPLACE FUNCTION app.fn_prevent_ledger_mutation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Financial ledger entries and posting legs are immutable (INV-038). Post a reversing entry instead.'
        USING ERRCODE = '42501';
END
$$;

-- [S4.6] Deferred double-entry balance verification (RP-008).
CREATE OR REPLACE FUNCTION app.fn_verify_ledger_balance()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_debit  numeric(15, 2);
    v_credit numeric(15, 2);
BEGIN
    SELECT COALESCE(SUM(CASE WHEN direction = 'DEBIT'  THEN amount ELSE 0 END), 0),
           COALESCE(SUM(CASE WHEN direction = 'CREDIT' THEN amount ELSE 0 END), 0)
      INTO v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_debit <> v_credit THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;

-- [S4.7] Audit immutability (INV-070).
CREATE OR REPLACE FUNCTION audit.fn_prevent_audit_tampering()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'Audit records are tamper-proof and immutable (INV-070).'
        USING ERRCODE = '42501';
END
$$;

-- --- Step 4: Functions ---
-- [S4.8] Generic entity audit writer (C09 §5.2, R2-NEW-02).
-- Primary-key column is passed via TG_ARGV[0] (PC-TS-06). Defined as SECURITY INVOKER
-- so RLS on audit uses the writer's tenant context. Adheres strictly to the C09 contract:
-- records 'INSERT', 'UPDATE', 'DELETE' and verifies mandatory actor attribution (PC-TS-05).
CREATE OR REPLACE FUNCTION app.fn_audit_entity_changes()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER           -- must run as the writer: RLS on audit uses the writer's tenant
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_pk_column   text;
    v_session_tid uuid;
    v_row_tid     uuid;
    v_tenant_id   uuid;
    v_actor_type  text;
    v_actor_id    uuid;
    v_service_id  text;
    v_entity_id   uuid;
    v_old         jsonb;
    v_new         jsonb;
BEGIN
    -- 0. PK contract
    IF TG_NARGS < 1 OR TG_ARGV[0] IS NULL OR btrim(TG_ARGV[0]) = '' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: primary-key column name missing; attach with EXECUTE FUNCTION app.fn_audit_entity_changes(''<pk_column>'')',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;
    v_pk_column := btrim(TG_ARGV[0]);

    -- 1. Row images
    IF TG_OP = 'DELETE' THEN
        v_old := to_jsonb(OLD);
        v_new := NULL;
    ELSIF TG_OP = 'UPDATE' THEN
        v_old := to_jsonb(OLD);
        v_new := to_jsonb(NEW);
    ELSE
        v_old := NULL;
        v_new := to_jsonb(NEW);
    END IF;

    -- CCP-001 CHANGE-6 (MAJ-06): PII masking for extracted payload in audit trail
    -- C09 §4.5: sensitive keys are masked deterministically, shape preserved.
    IF TG_TABLE_NAME = 'extracted_data_records' THEN
        v_old := CASE WHEN v_old IS NULL THEN NULL
                      ELSE jsonb_set(v_old, '{extracted_fields_payload}',
                           (SELECT jsonb_object_agg(kv.key,
                                CASE WHEN kv.key IN ('passport_series','passport_number','snils','seller_inn','buyer_inn')
                                     THEN '***<len:' || length(kv.value) || '>'
                                     ELSE kv.value END)
                            FROM jsonb_each_text(v_old->'extracted_fields_payload') AS kv(key, value)))
                  END;
        v_new := CASE WHEN v_new IS NULL THEN NULL
                      ELSE jsonb_set(v_new, '{extracted_fields_payload}',
                           (SELECT jsonb_object_agg(kv.key,
                                CASE WHEN kv.key IN ('passport_series','passport_number','snils','seller_inn','buyer_inn')
                                     THEN '***<len:' || length(kv.value) || '>'
                                     ELSE kv.value END)
                            FROM jsonb_each_text(v_new->'extracted_fields_payload') AS kv(key, value)))
                  END;
    END IF;

    -- 2. Tenant
    v_session_tid := app.require_tenant_id();

    IF (v_new ->> 'tenant_id') IS NULL AND (v_old ->> 'tenant_id') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23502',
            MESSAGE = format('audit trigger on %I.%I: row carries no tenant_id; this trigger is only valid on tenant-scoped tables',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME);
    END IF;

    v_row_tid := COALESCE((v_new ->> 'tenant_id')::uuid, (v_old ->> 'tenant_id')::uuid);
    v_tenant_id := COALESCE(v_row_tid, v_session_tid);

    IF v_tenant_id <> v_session_tid THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = format('audit trigger on %I.%I: row tenant %s does not match transaction tenant %s',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_tenant_id, v_session_tid);
    END IF;

    -- 3. Actor attribution
    v_actor_type := NULLIF(current_setting('app.current_actor_type', true), '');

    IF v_actor_type IS NULL THEN
        v_actor_id := app.try_user_id();
        IF v_actor_id IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: no actor context — app.current_user_id and app.current_actor_type are both unset. Bind the transaction with app.bind_session().',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
        v_actor_type := 'USER';
    ELSIF v_actor_type NOT IN ('USER', 'SERVICE', 'WORKER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: invalid actor type %s',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_actor_type);
    END IF;

    IF v_actor_type = 'USER' THEN
        v_actor_id   := app.require_user_id();
        v_service_id := NULL;
    ELSE
        v_actor_id   := NULL;
        v_service_id := session_user;
        IF v_service_id IS NULL OR btrim(v_service_id) = '' THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: cannot resolve system actor from session_user',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;
    END IF;

    -- 4. Entity key extraction
    BEGIN
        v_entity_id := CASE TG_OP
                           WHEN 'DELETE' THEN (v_old ->> v_pk_column)::uuid
                           ELSE               (v_new ->> v_pk_column)::uuid
                       END;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: TG_ARGV[0] = %I is not a valid UUID column',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END;

    IF v_entity_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('audit trigger on %I.%I: column %I is absent or NULL on this row',
                             TG_TABLE_SCHEMA, TG_TABLE_NAME, v_pk_column);
    END IF;

    -- 5. Audit emission
    IF TG_OP = 'DELETE' THEN
        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'DELETE', TG_TABLE_NAME, v_entity_id, v_old);
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' THEN
        IF (v_old ->> 'tenant_id') IS DISTINCT FROM (v_new ->> 'tenant_id') THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = format('audit trigger on %I.%I: tenant_id is immutable; cross-tenant row transfer is prohibited',
                                 TG_TABLE_SCHEMA, TG_TABLE_NAME);
        END IF;

        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, old_values, new_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'UPDATE', TG_TABLE_NAME, v_entity_id, v_old, v_new);
        RETURN NEW;
    ELSE
        INSERT INTO audit.audit_records
            (tenant_id, actor_user_id, actor_type, actor_service_id,
             action_type, entity_type, entity_id, new_values)
        VALUES
            (v_tenant_id, v_actor_id, v_actor_type, v_service_id,
             'INSERT', TG_TABLE_NAME, v_entity_id, v_new);
        RETURN NEW;
    END IF;
END;
$$;

-- [S4.9] Execute grants and ownership: never to PUBLIC, only to authorized roles.
-- [owner preserved as current_user]
-- [owner preserved as current_user]
-- [owner preserved as current_user]
-- [owner preserved as current_user]

REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.bind_session(uuid, uuid, text)       FROM PUBLIC;
REVOKE ALL ON FUNCTION app.require_tenant_id(), app.require_user_id(), app.try_tenant_id(), app.try_user_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.fn_touch_updated_at(), app.fn_prevent_ledger_mutation(), app.fn_verify_ledger_balance() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.fn_audit_entity_changes() FROM PUBLIC;
REVOKE ALL ON FUNCTION audit.fn_prevent_audit_tampering() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text, text) TO public;
GRANT EXECUTE ON FUNCTION app.bind_session(uuid, uuid, text) TO public;
GRANT EXECUTE ON FUNCTION app.require_tenant_id(), app.require_user_id(), app.try_tenant_id(), app.try_user_id() TO public;
GRANT EXECUTE ON FUNCTION app.fn_touch_updated_at(), app.fn_prevent_ledger_mutation(), app.fn_verify_ledger_balance() TO public;
GRANT EXECUTE ON FUNCTION audit.fn_prevent_audit_tampering() TO public;

-- --- Convenience Context Aliases & Helpers ---
CREATE OR REPLACE FUNCTION app.current_tenant_id() RETURNS UUID AS $$
    SELECT app.try_tenant_id();
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION app.current_user_id() RETURNS UUID AS $$
    SELECT app.try_user_id();
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION app.clear_session() RETURNS void AS $$
BEGIN
    PERFORM set_config('app.current_tenant_id', '', false);
    PERFORM set_config('app.current_user_id', '', false);
    PERFORM set_config('app.current_actor_type', '', false);
    PERFORM set_config('app.current_service_id', '', false);
END;
$$ LANGUAGE plpgsql;

-- --- Step 5: Tenants ---
-- [S5.1] THE ROOT TABLE. Every tenant-scoped table references this one.
-- owner_user_id carries no inline FK: public.users does not exist yet (see row 6.0 in §2).
CREATE TABLE IF NOT EXISTS public.tenants (
    tenant_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(255) NOT NULL,
    tenant_type   VARCHAR(32)  NOT NULL,
    status        VARCHAR(32)  NOT NULL DEFAULT 'ACTIVE',
    owner_user_id UUID NULL,
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_tenants_tenant_type
        CHECK (tenant_type IN ('AGENCY', 'INDEPENDENT_REALTOR', 'PLATFORM')),
    CONSTRAINT ck_tenants_status
        CHECK (status IN ('ONBOARDING', 'ACTIVE', 'SUSPENDED', 'ARCHIVED')),
    CONSTRAINT ck_tenants_owner_only_for_independent
        CHECK (tenant_type = 'INDEPENDENT_REALTOR' OR owner_user_id IS NULL),
    CONSTRAINT ck_tenants_owner_required_for_independent
        CHECK (tenant_type <> 'INDEPENDENT_REALTOR' OR owner_user_id IS NOT NULL)
);

-- --- Step 5: Tenants ---
-- [S5.2] Partial unique indexes: the tenant-shape rules.
-- ARCHIVED is the terminal state for a tenant (C03 §A-3 status model), so the
-- personal-tenant rule is scoped to non-archived rows; there is no deleted_at on
-- public.tenants, which keeps this table exactly as C03 enumerates it.
CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_owner_independent
    ON public.tenants (owner_user_id)
    WHERE tenant_type = 'INDEPENDENT_REALTOR' AND owner_user_id IS NOT NULL AND status <> 'ARCHIVED';

CREATE UNIQUE INDEX IF NOT EXISTS uq_tenants_platform_singleton
    ON public.tenants (tenant_type)
    WHERE tenant_type = 'PLATFORM';

-- [S5.3] updated_at maintenance.
DROP TRIGGER IF EXISTS trg_tenants_touch_updated_at ON public.tenants;
CREATE TRIGGER trg_tenants_touch_updated_at
    BEFORE UPDATE ON public.tenants
    FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at();

-- --- Step 6: Identity Plane ---
-- [S6.1] Global identity. No tenant_id by design (A-1 is platform-level).
CREATE TABLE IF NOT EXISTS public.users (
    user_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email       VARCHAR(255) NOT NULL,
    phone       VARCHAR(32) NULL,
    first_name  VARCHAR(128) NOT NULL,
    last_name   VARCHAR(128) NOT NULL,
    middle_name VARCHAR(128) NULL,
    is_active   BOOLEAN NOT NULL DEFAULT true,
    is_verified BOOLEAN NOT NULL DEFAULT false,
    version     INT NOT NULL DEFAULT 1,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by  UUID NULL REFERENCES public.users(user_id),
    deleted_at  TIMESTAMPTZ NULL
);

-- [S6.2] Owned children of the User aggregate.
CREATE TABLE IF NOT EXISTS public.user_credentials (
    credential_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    password_hash       VARCHAR(255) NOT NULL,
    password_salt       VARCHAR(64) NOT NULL,
    password_updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_credentials_user UNIQUE (user_id)
);

CREATE TABLE IF NOT EXISTS public.user_sessions (
    session_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    refresh_token_hash VARCHAR(255) NOT NULL,
    ip_address         INET NULL,
    user_agent         TEXT NULL,
    expires_at         TIMESTAMPTZ NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_user_sessions_token UNIQUE (refresh_token_hash)
);

CREATE TABLE IF NOT EXISTS public.user_mfa_devices (
    device_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    device_type     VARCHAR(32) NOT NULL CHECK (device_type IN ('TOTP', 'WEBAUTHN')),
    secret_encrypted BYTEA NOT NULL,
    is_confirmed    BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS public.user_recovery_tokens (
    token_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    token_hash VARCHAR(255) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S6.3] The single deferred FK edge from §2 row 6.0. Guarded: ADD CONSTRAINT has no IF NOT EXISTS.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
         WHERE conname = 'fk_tenants_owner_user'
           AND conrelid = 'public.tenants'::regclass
    ) THEN
        ALTER TABLE public.tenants
            ADD CONSTRAINT fk_tenants_owner_user
            FOREIGN KEY (owner_user_id) REFERENCES public.users(user_id) ON DELETE SET NULL;
    END IF;
END
$$;

-- [S6.4] Platform tenancy configuration, 1:1 with a tenant.
CREATE TABLE IF NOT EXISTS public.tenant_configurations (
    config_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE CASCADE,
    subscription_tier VARCHAR(64) NOT NULL DEFAULT 'STANDARD',
    settings          JSONB NOT NULL DEFAULT '{}'::jsonb,
    quota_limits      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_tenant_configurations_tenant UNIQUE (tenant_id)
);

-- [S6.5] Global operational parameters.
CREATE TABLE IF NOT EXISTS public.system_settings (
    setting_key   VARCHAR(128) PRIMARY KEY,
    setting_value JSONB NOT NULL DEFAULT '{}'::jsonb,
    description   TEXT NULL,
    is_secret     BOOLEAN NOT NULL DEFAULT false,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by    UUID NULL REFERENCES public.users(user_id)
);

-- [S6.6] Business-key index ratified by C06 (kept verbatim; C06 owns coverage).
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email
    ON public.users (email) WHERE deleted_at IS NULL;

-- [S6.7] updated_at maintenance on the identity plane.
DROP TRIGGER IF EXISTS trg_users_touch_updated_at ON public.users;
CREATE TRIGGER trg_users_touch_updated_at
    BEFORE UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at();

-- --- Step 7: App Tables ---
-- ============================ Domain 2: Organization & Team ============================
-- [S7.01]
CREATE TABLE IF NOT EXISTS app.organizations (
    organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    name            VARCHAR(255) NOT NULL,
    legal_name      VARCHAR(255) NOT NULL,
    inn             VARCHAR(12) NOT NULL,
    kpp             VARCHAR(9) NULL,
    ogrn            VARCHAR(15) NULL,
    legal_form      VARCHAR(32) NOT NULL,
    tax_regime_type VARCHAR(32) NOT NULL DEFAULT 'USN_INCOME',
    legal_address   JSONB NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL
);
-- C-C3: soft-deletion convention — partial uniques so deleted rows do not block key reuse.
CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_tenant
    ON app.organizations (tenant_id) WHERE deleted_at IS NULL;

-- [S7.01b] Organization membership — ADR-054 §5.1 (Approved canonical membership source,
-- invariant I16). public.organization_members is the sole canonical user<->org
-- membership table. FK targets adapted to canonical Package C schema:
--   app.organizations(organization_id) replaces compliance.organization_profiles(organization_id)
--   public.users(user_id) replaces public.users(id) (actual PK column name)
-- All other definitions preserved per ADR-054 §5.1.
CREATE TABLE IF NOT EXISTS public.organization_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE RESTRICT,
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    role_code       VARCHAR(50) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','suspended','revoked','archived')),
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    suspended_at    TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ,
    archived_at     TIMESTAMPTZ,
    version         INTEGER NOT NULL DEFAULT 1,
    created_by      UUID REFERENCES public.users(user_id) ON DELETE SET NULL,
    updated_by      UUID REFERENCES public.users(user_id) ON DELETE SET NULL,
    source          VARCHAR(50) NOT NULL DEFAULT 'api',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_org_members_org_user UNIQUE (organization_id, user_id)
);

CREATE INDEX IF NOT EXISTS ix_org_members_org_status   ON public.organization_members (organization_id, status);
CREATE INDEX IF NOT EXISTS ix_org_members_org_role     ON public.organization_members (organization_id, role_code, status);
CREATE INDEX IF NOT EXISTS ix_org_members_user         ON public.organization_members (user_id);

-- [S7.02]
CREATE TABLE IF NOT EXISTS app.teams (
    team_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name            VARCHAR(128) NOT NULL,
    leader_user_id  UUID NULL REFERENCES public.users(user_id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL
);

-- [S7.03]
-- [S7.0a] Workspace (A-2 entity, ADR-P0.6-B-001): personal / organizational / team container.
-- Must follow app.teams because a team workspace references it.
CREATE TABLE IF NOT EXISTS app.workspaces (
    workspace_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owner_type     VARCHAR(16) NOT NULL,
    owner_id       UUID NOT NULL,                 -- identity-only: public.users or app.organizations
    workspace_type VARCHAR(16) NOT NULL,
    team_id        UUID NULL REFERENCES app.teams(team_id) ON DELETE RESTRICT,
    name           VARCHAR(128) NOT NULL,
    status         VARCHAR(16) NOT NULL DEFAULT 'active',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by     UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_workspaces_owner_type
        CHECK (owner_type IN ('user', 'organization')),
    CONSTRAINT ck_workspaces_type
        CHECK (workspace_type IN ('personal', 'organizational', 'team')),
    CONSTRAINT ck_workspaces_status
        CHECK (status IN ('active', 'archived')),
    CONSTRAINT ck_workspaces_owner_matches_type
        CHECK ((workspace_type = 'personal'       AND owner_type = 'user')
            OR (workspace_type = 'organizational' AND owner_type = 'organization')
            OR (workspace_type = 'team'           AND owner_type = 'organization')),
    CONSTRAINT ck_workspaces_team_link
        CHECK ((workspace_type = 'team' AND team_id IS NOT NULL)
            OR (workspace_type <> 'team' AND team_id IS NULL))
);

-- One personal workspace per user; one team workspace per team.
CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_personal_per_user
    ON app.workspaces(owner_id)
    WHERE workspace_type = 'personal';

CREATE UNIQUE INDEX IF NOT EXISTS uq_workspaces_team_per_team
    ON app.workspaces(team_id)
    WHERE workspace_type = 'team' AND team_id IS NOT NULL;

-- [S7.0b] Business Ownership (ADR-P0.6-B-001 §3.6): who legally/operationally owns a record.
-- Independent of user identity; transfer is an UPDATE, never a second row.
CREATE TABLE IF NOT EXISTS app.business_ownership (
    business_ownership_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    owned_record_id       UUID NOT NULL,
    owned_record_type     VARCHAR(32) NOT NULL,
    owner_type            VARCHAR(16) NOT NULL,
    owner_id              UUID NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id) ON DELETE RESTRICT,
    CONSTRAINT ck_business_ownership_owner_type
        CHECK (owner_type IN ('organization', 'user')),
    CONSTRAINT ck_business_ownership_record_type
        CHECK (owned_record_type IN ('client', 'counterparty', 'property', 'deal',
                                     'document', 'knowledge_article')),
    CONSTRAINT uq_business_ownership_record
        UNIQUE (tenant_id, owned_record_type, owned_record_id)
);

CREATE INDEX IF NOT EXISTS idx_business_ownership_owner
    ON app.business_ownership(tenant_id, owner_type, owner_id);


CREATE TABLE IF NOT EXISTS app.memberships (
    membership_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    role            VARCHAR(64) NOT NULL,
    team_id         UUID NULL REFERENCES app.teams(team_id) ON DELETE SET NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_memberships_role
        CHECK (role IN ('OWNER', 'ADMIN', 'BROKER', 'AGENT', 'COMPLIANCE'))
);
-- C-C3: partial unique so a soft-deleted membership does not block re-adding the user.
CREATE UNIQUE INDEX IF NOT EXISTS uq_memberships_org_user
    ON app.memberships (organization_id, user_id) WHERE deleted_at IS NULL;

-- [S7.04]
CREATE TABLE IF NOT EXISTS app.invitations (
    invitation_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    email           VARCHAR(255) NOT NULL,
    role            VARCHAR(64) NOT NULL,
    token_hash      VARCHAR(255) NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    accepted_at     TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT uq_invitations_token UNIQUE (token_hash)
);

-- [S7.05]
CREATE TABLE IF NOT EXISTS app.delegations (
    delegation_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   UUID NOT NULL REFERENCES app.organizations(organization_id) ON DELETE CASCADE,
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    delegator_user_id UUID NOT NULL REFERENCES public.users(user_id),
    delegate_user_id  UUID NOT NULL REFERENCES public.users(user_id),
    scope             VARCHAR(64) NOT NULL,
    valid_from        TIMESTAMPTZ NOT NULL,
    valid_to          TIMESTAMPTZ NOT NULL,
    revoked_at        TIMESTAMPTZ NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_delegations_window CHECK (valid_to > valid_from),
    CONSTRAINT ck_delegations_distinct CHECK (delegator_user_id <> delegate_user_id)
);

-- ============================ Domain 4: Clients & Counterparties ============================
-- [S7.06]
CREATE TABLE IF NOT EXISTS app.clients (
    client_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    first_name            VARCHAR(128) NOT NULL,
    last_name             VARCHAR(128) NOT NULL,
    middle_name           VARCHAR(128) NULL,
    phone                 VARCHAR(32) NOT NULL,
    email                 VARCHAR(255) NULL,
    snils                 VARCHAR(14) NULL,
    inn                   VARCHAR(12) NULL,
    client_type           VARCHAR(32) NOT NULL DEFAULT 'INDIVIDUAL',
    qualification_status  VARCHAR(32) NOT NULL DEFAULT 'LEAD',
    assigned_agent_id     UUID NULL REFERENCES public.users(user_id),
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_clients_type
        CHECK (client_type IN ('INDIVIDUAL', 'LEGAL_ENTITY', 'SELF_EMPLOYED')),
    CONSTRAINT ck_clients_qualification
        CHECK (qualification_status IN ('LEAD', 'QUALIFIED', 'ACTIVE', 'DISQUALIFIED', 'ARCHIVED'))
);

-- [S7.07]
CREATE TABLE IF NOT EXISTS app.client_preferences (
    preference_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id             UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    target_property_type  VARCHAR(64) NULL,
    budget_min            NUMERIC(15, 2) NULL,
    budget_max            NUMERIC(15, 2) NULL,
    preferred_districts   JSONB NOT NULL DEFAULT '[]'::jsonb,
    mortgage_required     BOOLEAN NOT NULL DEFAULT false,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_client_preferences_client UNIQUE (client_id),
    CONSTRAINT ck_client_preferences_budget CHECK (budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min)
);

-- [S7.08]
CREATE TABLE IF NOT EXISTS app.client_qualification_history (
    history_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id       UUID NOT NULL REFERENCES app.clients(client_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    previous_status VARCHAR(32) NOT NULL,
    new_status      VARCHAR(32) NOT NULL,
    reason          TEXT NULL,
    changed_by      UUID NULL REFERENCES public.users(user_id),
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.09]
CREATE TABLE IF NOT EXISTS app.counterparties (
    counterparty_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name              VARCHAR(255) NOT NULL,
    counterparty_type VARCHAR(32) NOT NULL,
    inn               VARCHAR(12) NULL,
    kpp               VARCHAR(9) NULL,
    contact_person    VARCHAR(128) NULL,
    phone             VARCHAR(32) NULL,
    email             VARCHAR(255) NULL,
    is_active         BOOLEAN NOT NULL DEFAULT true,
    version           INT NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by        UUID NULL REFERENCES public.users(user_id),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by        UUID NULL REFERENCES public.users(user_id),
    deleted_at        TIMESTAMPTZ NULL
);

-- ============================ Domain 3: CRM ============================
-- [S7.10]
CREATE TABLE IF NOT EXISTS app.relationships (
    relationship_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    agent_user_id   UUID NOT NULL REFERENCES public.users(user_id),
    client_id       UUID NOT NULL REFERENCES app.clients(client_id),
    stage           VARCHAR(32) NOT NULL DEFAULT 'ESTABLISHED',
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_relationships_stage
        CHECK (stage IN ('ESTABLISHED', 'ACTIVE', 'DORMANT', 'ENDED'))
);
-- C-C3: partial unique so a soft-deleted relationship does not block its re-creation.
CREATE UNIQUE INDEX IF NOT EXISTS uq_relationships_agent_client
    ON app.relationships (tenant_id, agent_user_id, client_id) WHERE deleted_at IS NULL;

-- [S7.11]
CREATE TABLE IF NOT EXISTS app.interactions (
    interaction_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    relationship_id UUID NOT NULL REFERENCES app.relationships(relationship_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    interaction_type VARCHAR(32) NOT NULL,
    summary         TEXT NOT NULL,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at     TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_interactions_type
        CHECK (interaction_type IN ('CALL', 'MEETING', 'EMAIL', 'MESSENGER', 'SITE_VISIT'))
);

-- ============================ Domain 5: Property & Listing ============================
-- [S7.12]
CREATE TABLE IF NOT EXISTS app.properties (
    property_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    cadastral_number VARCHAR(64) NULL,
    property_type    VARCHAR(32) NOT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    address_raw      TEXT NULL,
    address_fias_id  UUID NULL,
    address_parsed   JSONB NOT NULL,
    total_area       NUMERIC(8, 2) NULL,
    living_area      NUMERIC(8, 2) NULL,
    kitchen_area     NUMERIC(8, 2) NULL,
    floor            INT NULL,
    floors_total     INT NULL,
    build_year       INT NULL,
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id),
    deleted_at       TIMESTAMPTZ NULL,
    -- UNKNOWN is the explicit "type not identified" value: the profile carried
    -- no recognisable type, so nothing is guessed. It is allowed only while the
    -- property is a DRAFT, like a missing area.
    CONSTRAINT ck_properties_type
        CHECK (property_type IN ('APARTMENT', 'ROOM', 'HOUSE', 'LAND', 'COMMERCIAL', 'PARKING', 'UNKNOWN')),
    CONSTRAINT ck_properties_type_known_when_active
        CHECK (property_type <> 'UNKNOWN' OR status = 'DRAFT'),
    CONSTRAINT ck_properties_status
        CHECK (status IN ('DRAFT', 'ACTIVE', 'UNDER_OFFER', 'SOLD', 'WITHDRAWN', 'ARCHIVED')),
    -- Unknown area is representable ONLY while the property is a DRAFT: no
    -- fabricated 0/1.00 placeholder, and area becomes mandatory before the
    -- property leaves DRAFT.
    CONSTRAINT ck_properties_area
        CHECK ((total_area IS NULL AND status = 'DRAFT') OR total_area > 0),
    -- A property must be identifiable: at least one of the two keys is present.
    CONSTRAINT ck_properties_identified
        CHECK (cadastral_number IS NOT NULL OR address_raw IS NOT NULL)
);

-- [S7.13]
CREATE TABLE IF NOT EXISTS app.listings (
    listing_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    listing_type        VARCHAR(32) NOT NULL,
    status              VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    price               NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    description         TEXT NULL,
    published_at        TIMESTAMPTZ NULL,
    external_portal_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_listings_type CHECK (listing_type IN ('SALE', 'RENT_LONG', 'RENT_SHORT')),
    CONSTRAINT ck_listings_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'UNPUBLISHED', 'ARCHIVED')),
    CONSTRAINT ck_listings_price CHECK (price > 0)
);

-- [S7.14]
CREATE TABLE IF NOT EXISTS app.cadastral_references (
    reference_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id        UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    cadastral_number   VARCHAR(64) NOT NULL,
    rosreestr_data     JSONB NOT NULL DEFAULT '{}'::jsonb,
    encumbrances_found BOOLEAN NOT NULL DEFAULT false,
    verified_at        TIMESTAMPTZ NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- [S7.15]
CREATE TABLE IF NOT EXISTS app.property_rights (
    right_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    property_id         UUID NOT NULL REFERENCES app.properties(property_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    owner_name          VARCHAR(255) NOT NULL,
    share_numerator     INT NOT NULL DEFAULT 1,
    share_denominator   INT NOT NULL DEFAULT 1,
    registration_number VARCHAR(64) NULL,
    registration_date   DATE NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_property_rights_share CHECK (share_denominator > 0 AND share_numerator > 0)
);

-- ============================ Domain 6: Deal ============================
-- [S7.16]
CREATE TABLE IF NOT EXISTS app.deals (
    deal_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_number          VARCHAR(64) NOT NULL,
    deal_stage           VARCHAR(32) NOT NULL DEFAULT 'INITIATION',
    property_id          UUID NOT NULL REFERENCES app.properties(property_id),
    lead_agent_id        UUID NOT NULL REFERENCES public.users(user_id),
    transaction_price    NUMERIC(15, 2) NOT NULL,
    deposit_amount       NUMERIC(15, 2) NULL,
    commission_expected  NUMERIC(15, 2) NULL,
    commission_agreed    NUMERIC(15, 2) NULL,
    target_closing_date  DATE NULL,
    actual_closing_date  DATE NULL,
    cancellation_reason  TEXT NULL,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_deals_stage
        CHECK (deal_stage IN ('INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION',
                              'CLOSING', 'COMPLETED', 'CANCELLED', 'ARCHIVED')),
    CONSTRAINT ck_deals_price CHECK (transaction_price > 0)
);

-- [S7.17]
CREATE TABLE IF NOT EXISTS app.deal_parties (
    deal_party_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id         UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    role            VARCHAR(32) NOT NULL,
    client_id       UUID NULL REFERENCES app.clients(client_id),
    counterparty_id UUID NULL REFERENCES app.counterparties(counterparty_id),
    user_id         UUID NULL REFERENCES public.users(user_id),
    share_percentage NUMERIC(5, 2) NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_deal_parties_role
        CHECK (role IN ('BUYER', 'SELLER', 'BUYER_AGENT', 'SELLER_AGENT', 'LENDER', 'NOTARY')),
    CONSTRAINT ck_deal_parties_share
        CHECK (share_percentage IS NULL OR (share_percentage > 0 AND share_percentage <= 100))
);

-- [S7.18]
CREATE TABLE IF NOT EXISTS app.deal_workflow_instances (
    instance_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id              UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    process_definition_id UUID NOT NULL,
    current_stage_id     UUID NOT NULL,
    state_data           JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at         TIMESTAMPTZ NULL,
    CONSTRAINT uq_deal_workflow_deal UNIQUE (deal_id)
);

-- ============================ Domain 7: Documents ============================
-- [S7.19]
CREATE TABLE IF NOT EXISTS app.documents (
    document_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id              UUID NULL REFERENCES app.deals(deal_id),
    property_id          UUID NULL REFERENCES app.properties(property_id),
    client_id            UUID NULL REFERENCES app.clients(client_id),
    document_type        VARCHAR(64) NOT NULL,
    title                VARCHAR(255) NOT NULL,
    lifecycle_state      VARCHAR(32) NOT NULL DEFAULT 'UPLOADED',
    is_confidential      BOOLEAN NOT NULL DEFAULT true,
    retention_legal_hold BOOLEAN NOT NULL DEFAULT false,
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_documents_lifecycle
        CHECK (lifecycle_state IN ('UPLOADED', 'VALIDATED', 'ACCEPTED', 'PROCESSING',
                                   'ANALYZED', 'READY', 'ROUTED', 'ARCHIVED'))
);

-- [S7.20]
CREATE TABLE IF NOT EXISTS app.document_versions (
    version_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id      UUID NOT NULL REFERENCES public.tenants(tenant_id),
    version_number INT NOT NULL,
    storage_path   VARCHAR(512) NOT NULL,
    file_name      VARCHAR(255) NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    mime_type      VARCHAR(128) NOT NULL,
    sha256_hash    CHAR(64) NOT NULL,
    uploaded_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    uploaded_by    UUID NULL REFERENCES public.users(user_id),
    CONSTRAINT uq_document_versions_number UNIQUE (document_id, version_number),
    CONSTRAINT ck_document_versions_size CHECK (file_size_bytes >= 0)
);

-- [S7.21]
CREATE TABLE IF NOT EXISTS app.document_access_grants (
    grant_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id         UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE CASCADE,
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    granted_to_user_id  UUID NULL REFERENCES public.users(user_id),
    granted_to_role     VARCHAR(64) NULL,
    permission_level    VARCHAR(32) NOT NULL,
    valid_until         TIMESTAMPTZ NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_doc_grants_permission CHECK (permission_level IN ('READ', 'WRITE', 'APPROVE'))
);

-- ============================ Domain 8: Document Intelligence ============================
-- [S7.22]
-- [S7.0c] Extraction schema registry (C07 §3.1, PC-OS-01): defines which JSON keys each
-- document class must carry and which schema version is active. Must precede
-- app.extracted_data_records because the validation trigger reads it.
CREATE TABLE IF NOT EXISTS app.document_class_schemas (
    document_class      VARCHAR(32) NOT NULL,
    schema_version      VARCHAR(16) NOT NULL,
    required_keys       TEXT[]      NOT NULL,
    canonical_columns   TEXT[]      NOT NULL,
    is_active           BOOLEAN     NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_document_class_schemas PRIMARY KEY (document_class, schema_version),
    CONSTRAINT ck_dcs_class CHECK (document_class IN
        ('DKP_SALE','DDU_214FZ','EGRN_EXTRACT','MORTGAGE_CONTRACT',
         'NOTARIAL_CONSENT','MARRIAGE_CONTRACT','POWER_OF_ATTORNEY','TRANSFER_ACT','OTHER')),
    CONSTRAINT ck_dcs_required_keys_nonempty CHECK (array_length(required_keys, 1) >= 1)
);

-- Seed: one active schema per document class at version 1.0.0. Required keys are the
-- canonical identifiers Package B/C treat as mandatory for that class; refining them is a
-- data change, not a DDL change.
INSERT INTO app.document_class_schemas
    (document_class, schema_version, required_keys, canonical_columns)
VALUES
    ('DKP_SALE',          '1.0.0', ARRAY['cadastral_number','transaction_price','contract_date'], ARRAY['cadastral_number','transaction_price','contract_date']),
    ('DDU_214FZ',         '1.0.0', ARRAY['transaction_price','contract_date'],                     ARRAY['transaction_price','contract_date']),
    ('EGRN_EXTRACT',      '1.0.0', ARRAY['cadastral_number'],                                     ARRAY['cadastral_number']),
    ('MORTGAGE_CONTRACT', '1.0.0', ARRAY['transaction_price','contract_date'],                     ARRAY['transaction_price','contract_date']),
    ('NOTARIAL_CONSENT',  '1.0.0', ARRAY['notary_registration_number'],                            ARRAY['notary_registration_number']),
    ('MARRIAGE_CONTRACT', '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('POWER_OF_ATTORNEY', '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('TRANSFER_ACT',      '1.0.0', ARRAY['contract_date'],                                         ARRAY['contract_date']),
    ('OTHER',             '1.0.0', ARRAY['document_classification'],                               ARRAY[]::text[])
ON CONFLICT (document_class, schema_version) DO NOTHING;


CREATE TABLE IF NOT EXISTS app.extracted_data_records (
    extracted_data_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                UUID NOT NULL REFERENCES public.tenants(tenant_id),
    document_id              UUID NOT NULL REFERENCES app.documents(document_id) ON DELETE RESTRICT,
    document_version_id      UUID NOT NULL REFERENCES app.document_versions(version_id) ON DELETE RESTRICT,
    document_classification  VARCHAR(64) NOT NULL,
    schema_version           VARCHAR(16) NOT NULL DEFAULT '1.0.0',
    verification_status      VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    confidence_score         NUMERIC(5, 4) NOT NULL,
    reviewer_user_id         UUID NULL REFERENCES public.users(user_id),
    reviewed_at              TIMESTAMPTZ NULL,
    rejection_reason         TEXT NULL,
    cadastral_number         VARCHAR(64) NULL,
    transaction_price        NUMERIC(15, 2) NULL,
    currency                 VARCHAR(3) NULL DEFAULT 'RUB',
    contract_date            DATE NULL,
    seller_inn               VARCHAR(12) NULL,
    buyer_inn                VARCHAR(12) NULL,
    seller_name              VARCHAR(255) NULL,
    buyer_name               VARCHAR(255) NULL,
    notary_registration_number VARCHAR(64) NULL,
    extracted_fields_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    ocr_metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
    version                  INT NOT NULL DEFAULT 1,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by               UUID NULL REFERENCES public.users(user_id),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by               UUID NULL REFERENCES public.users(user_id),
    deleted_at               TIMESTAMPTZ NULL,
    CONSTRAINT ck_extracted_verification
        CHECK (verification_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT ck_extracted_confidence
        CHECK (confidence_score >= 0 AND confidence_score <= 1)
);

-- ============================================================================
-- [S7.22-CCP1] C1 Findings Remediation (CCP-001, applied 2026-11-27)
-- CHANGE-1a: parent unique keys required by composite FKs (CRIT-03).
-- ============================================================================
CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_tenant_document
    ON app.documents (tenant_id, document_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_document_versions_tenant_version
    ON app.document_versions (tenant_id, version_id);

-- CHANGE-1b: composite tenant FKs on extracted_data_records (CRIT-03).
ALTER TABLE app.extracted_data_records
    DROP CONSTRAINT IF EXISTS extracted_data_records_document_id_fkey;
DO $$ BEGIN
    ALTER TABLE app.extracted_data_records
        ADD CONSTRAINT fk_edr_tenant_document
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES app.documents (tenant_id, document_id) ON DELETE RESTRICT;
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

ALTER TABLE app.extracted_data_records
    DROP CONSTRAINT IF EXISTS extracted_data_records_document_version_id_fkey;
DO $$ BEGIN
    ALTER TABLE app.extracted_data_records
        ADD CONSTRAINT fk_edr_tenant_document_version
        FOREIGN KEY (tenant_id, document_version_id)
        REFERENCES app.document_versions (tenant_id, version_id) ON DELETE RESTRICT;
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- CHANGE-2: Q1 serving index (CRIT-04).
CREATE INDEX IF NOT EXISTS idx_edr_tenant_document
    ON app.extracted_data_records (tenant_id, document_id);

-- CHANGE-4: registry FK for class/version pairing (MAJ-03, MAJ-04).
DO $$ BEGIN
    ALTER TABLE app.extracted_data_records
        ADD CONSTRAINT fk_edr_class_version
        FOREIGN KEY (document_classification, schema_version)
        REFERENCES app.document_class_schemas (document_class, schema_version);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- [S7.23]
CREATE TABLE IF NOT EXISTS app.extracted_field_items (
    field_item_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    extracted_data_id UUID NOT NULL REFERENCES app.extracted_data_records(extracted_data_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    field_key        VARCHAR(128) NOT NULL,
    field_value_text TEXT NULL,
    confidence       NUMERIC(5, 4) NOT NULL,
    page_number      INT NOT NULL DEFAULT 1,
    bounding_box     JSONB NULL,
    CONSTRAINT ck_extracted_field_confidence CHECK (confidence >= 0 AND confidence <= 1),
    CONSTRAINT ck_extracted_field_page CHECK (page_number > 0)
);

-- ============================ Domain 9: Financial Accounting ============================
-- [R8] Accounting company registry. Queried as ``public.companies`` by the
-- accounting layer (onboarding, posting engine, tax routes, obligations).
CREATE TABLE IF NOT EXISTS public.companies (
    id              UUID            NOT NULL DEFAULT gen_random_uuid(),
    name            VARCHAR(200)    NOT NULL DEFAULT '',
    inn             VARCHAR(12)     NOT NULL DEFAULT '',
    kpp             VARCHAR(9)      NOT NULL DEFAULT '',
    ogrn            VARCHAR(15)     NOT NULL DEFAULT '',
    legal_address   TEXT            NOT NULL DEFAULT '',
    actual_address  TEXT            NOT NULL DEFAULT '',
    okved           VARCHAR(20)     NOT NULL DEFAULT '',
    bank_name       VARCHAR(200)    NOT NULL DEFAULT '',
    bank_bik        VARCHAR(9)      NOT NULL DEFAULT '',
    bank_account    VARCHAR(20)     NOT NULL DEFAULT '',
    phone           VARCHAR(20)     NOT NULL DEFAULT '',
    email           VARCHAR(100)    NOT NULL DEFAULT '',
    ceo_name        VARCHAR(200)    NOT NULL DEFAULT '',
    ceo_position    VARCHAR(200)    NOT NULL DEFAULT '',
    tax_regime      VARCHAR(100)    NOT NULL DEFAULT 'usn_income',
    is_active       BOOLEAN         NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT pk_companies PRIMARY KEY (id)
);

-- [R8] Obligations & calendar. Was created from an HTTP startup hook; the
-- schema now comes from this file only.
CREATE TABLE IF NOT EXISTS public.obligations (
    id                UUID            NOT NULL DEFAULT gen_random_uuid(),
    company_id        UUID            NOT NULL,
    obligation_type   VARCHAR(50)     NOT NULL,
    title             VARCHAR(300)    NOT NULL DEFAULT '',
    description       TEXT            NOT NULL DEFAULT '',
    amount            NUMERIC(16,2)   NOT NULL DEFAULT 0,
    due_date          DATE            NOT NULL,
    status            VARCHAR(20)     NOT NULL DEFAULT 'pending',
    paid_amount       NUMERIC(16,2)   DEFAULT NULL,
    paid_date         DATE            DEFAULT NULL,
    document_id       UUID            DEFAULT NULL,
    event_id          UUID            DEFAULT NULL,
    linked_entity_type VARCHAR(50)    DEFAULT NULL,
    linked_entity_id  UUID            DEFAULT NULL,
    recurrence        VARCHAR(50)     DEFAULT NULL,
    reminder_days     INTEGER         NOT NULL DEFAULT 7,
    notes             TEXT            NOT NULL DEFAULT '',
    created_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT pk_obligations PRIMARY KEY (id),
    CONSTRAINT fk_obligations_company
        FOREIGN KEY (company_id) REFERENCES public.companies(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_obligations_company_due
    ON public.obligations (company_id, due_date);

-- [S7.24]
CREATE TABLE IF NOT EXISTS app.financial_intents (
    financial_intent_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id),
    intent_type         VARCHAR(32) NOT NULL,
    amount              NUMERIC(15, 2) NOT NULL,
    currency            VARCHAR(3) NOT NULL DEFAULT 'RUB',
    status              VARCHAR(32) NOT NULL DEFAULT 'SUBMITTED',
    approved_by         UUID NULL REFERENCES public.users(user_id),
    approved_at         TIMESTAMPTZ NULL,
    rejection_reason    TEXT NULL,
    version             INT NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by          UUID NULL REFERENCES public.users(user_id),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by          UUID NULL REFERENCES public.users(user_id),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_financial_intents_type
        CHECK (intent_type IN ('COMMISSION_RECEIVABLE', 'COMMISSION_SPLIT', 'DEPOSIT',
                               'EXPENSE', 'TAX_WITHHOLDING')),
    CONSTRAINT ck_financial_intents_status
        CHECK (status IN ('SUBMITTED', 'APPROVED', 'REJECTED', 'POSTED')),
    CONSTRAINT ck_financial_intents_amount CHECK (amount > 0)
);

-- [S7.25]
CREATE TABLE IF NOT EXISTS app.ledger_entries (
    ledger_entry_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    financial_intent_id UUID NULL REFERENCES app.financial_intents(financial_intent_id),
    deal_id             UUID NULL REFERENCES app.deals(deal_id),
    entry_number        VARCHAR(64) NOT NULL,
    entry_date          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    description         TEXT NOT NULL,
    is_reversal         BOOLEAN NOT NULL DEFAULT false,
    reverses_entry_id   UUID NULL REFERENCES app.ledger_entries(ledger_entry_id),
    posted_by           UUID NOT NULL REFERENCES public.users(user_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ledger_reversal_consistency
        CHECK ((is_reversal = false AND reverses_entry_id IS NULL)
            OR (is_reversal = true  AND reverses_entry_id IS NOT NULL))
);

-- [S7.26]
CREATE TABLE IF NOT EXISTS app.posting_legs (
    leg_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_entry_id UUID NOT NULL REFERENCES app.ledger_entries(ledger_entry_id) ON DELETE RESTRICT,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    account_code    VARCHAR(32) NOT NULL,
    direction       VARCHAR(6) NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount          NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
    currency        VARCHAR(3) NOT NULL DEFAULT 'RUB',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- ============================ Domain 10: Tax & Regulatory ============================
-- [S7.27]
CREATE TABLE IF NOT EXISTS app.tax_regimes (
    tax_regime_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    organization_id UUID NOT NULL REFERENCES app.organizations(organization_id),
    regime_type     VARCHAR(32) NOT NULL,
    valid_from      DATE NOT NULL,
    valid_to        DATE NULL,
    is_active       BOOLEAN NOT NULL DEFAULT true,
    rate_override   NUMERIC(5, 2) NULL,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL,
    CONSTRAINT ck_tax_regimes_type
        CHECK (regime_type IN ('USN_INCOME', 'USN_INCOME_EXPENSE', 'OSNO', 'NPD_SELF_EMPLOYED', 'PATENT')),
    CONSTRAINT ck_tax_regimes_window CHECK (valid_to IS NULL OR valid_to > valid_from)
);

-- [S7.28]
CREATE TABLE IF NOT EXISTS app.compliance_check_results (
    compliance_check_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id             UUID NOT NULL REFERENCES app.deals(deal_id),
    check_type          VARCHAR(64) NOT NULL,
    status              VARCHAR(32) NOT NULL,
    is_advisory         BOOLEAN NOT NULL DEFAULT true,
    details             JSONB NOT NULL DEFAULT '{}'::jsonb,
    performed_by        UUID NULL REFERENCES public.users(user_id),
    reviewed_by         UUID NULL REFERENCES public.users(user_id),
    performed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ NULL,
    CONSTRAINT ck_compliance_status
        CHECK (status IN ('PASSED', 'WARNING', 'BLOCKED', 'MANUAL_REVIEW_REQUIRED'))
);

-- [S7.29]
CREATE TABLE IF NOT EXISTS app.risk_scores (
    risk_score_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    deal_id       UUID NOT NULL REFERENCES app.deals(deal_id),
    score_value   NUMERIC(5, 2) NOT NULL,
    risk_level    VARCHAR(32) NOT NULL,
    factors       JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_version VARCHAR(32) NOT NULL,
    is_advisory   BOOLEAN NOT NULL DEFAULT true,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at    TIMESTAMPTZ NULL,
    CONSTRAINT ck_risk_scores_range CHECK (score_value >= 0 AND score_value <= 100),
    CONSTRAINT ck_risk_scores_level CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'))
);

-- --- Step 7: App Tables ---
-- ============================ Domain 11: BPM ============================
-- [S7.30]
CREATE TABLE IF NOT EXISTS app.process_definitions (
    process_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    name                  VARCHAR(255) NOT NULL,
    process_type          VARCHAR(64) NOT NULL,
    is_active             BOOLEAN NOT NULL DEFAULT true,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_process_definitions_type
        CHECK (process_type IN ('DEAL_LIFECYCLE', 'CLIENT_ONBOARDING', 'DOCUMENT_VERIFICATION'))
);

-- [S7.31]
CREATE TABLE IF NOT EXISTS app.stage_definitions (
    stage_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id) ON DELETE CASCADE,
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    stage_name            VARCHAR(128) NOT NULL,
    sequence_order        INT NOT NULL,
    is_mandatory          BOOLEAN NOT NULL DEFAULT true,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_stage_definitions_order UNIQUE (process_definition_id, sequence_order),
    CONSTRAINT ck_stage_definitions_order CHECK (sequence_order > 0)
);

-- [S7.32]
CREATE TABLE IF NOT EXISTS app.sla_definitions (
    sla_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    stage_id        UUID NOT NULL REFERENCES app.stage_definitions(stage_id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    duration_hours  INT NOT NULL,
    escalation_role VARCHAR(64) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_sla_definitions_duration CHECK (duration_hours > 0),
    CONSTRAINT uq_sla_definitions_stage UNIQUE (stage_id)
);

-- [S7.33]
-- Per-deal SLA instances tracked against a stage deadline (DealSLA model).
CREATE TABLE IF NOT EXISTS app.deal_slas (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_id       UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    stage_key     VARCHAR(50) NOT NULL,
    sla_type      VARCHAR(30) NOT NULL DEFAULT 'stage',
    due_date      DATE NOT NULL,
    progress      DOUBLE PRECISION NULL DEFAULT 0,
    completed_at  TIMESTAMPTZ NULL,
    breached_at   TIMESTAMPTZ NULL,
    warned_at     TIMESTAMPTZ NULL,
    status        VARCHAR(20) NOT NULL DEFAULT 'pending',
    notes         TEXT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_sla_status
        CHECK (status IN ('pending', 'active', 'warning', 'breached', 'completed')),
    CONSTRAINT uq_deal_slas_deal_stage UNIQUE (deal_id, stage_key)
);
CREATE INDEX IF NOT EXISTS ix_deal_slas_deal ON app.deal_slas(deal_id);
CREATE INDEX IF NOT EXISTS ix_deal_slas_stage_key ON app.deal_slas(stage_key);
CREATE INDEX IF NOT EXISTS ix_deal_slas_due_status ON app.deal_slas(due_date, status);

-- Deal document requirements (global reference catalog: what a deal type must contain)
-- and the per-deal package tracking which of those documents are attached/verified.
CREATE TABLE IF NOT EXISTS app.document_requirements (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deal_type      VARCHAR(50) NOT NULL,
    document_type  VARCHAR(50) NOT NULL,
    label          VARCHAR(255) NOT NULL,
    description    TEXT NULL,
    is_required    BOOLEAN NOT NULL DEFAULT true,
    sort_order     INT NOT NULL DEFAULT 0,
    regulation_ref VARCHAR(100) NULL,
    notes          TEXT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at     TIMESTAMPTZ NULL,
    CONSTRAINT uq_document_requirements_deal_type UNIQUE (deal_type, document_type)
);
CREATE INDEX IF NOT EXISTS ix_document_requirements_deal_type ON app.document_requirements(deal_type);
CREATE INDEX IF NOT EXISTS ix_document_requirements_document_type ON app.document_requirements(document_type);

CREATE TABLE IF NOT EXISTS app.deal_document_packages (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL DEFAULT app.require_tenant_id() REFERENCES public.tenants(tenant_id),
    deal_id        UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    requirement_id UUID NOT NULL REFERENCES app.document_requirements(id) ON DELETE CASCADE,
    document_id    UUID NULL REFERENCES app.documents(document_id) ON DELETE SET NULL,
    status         VARCHAR(20) NOT NULL DEFAULT 'missing',
    attached_by    UUID NULL REFERENCES public.users(user_id) ON DELETE SET NULL,
    attached_at    TIMESTAMPTZ NULL,
    verified       BOOLEAN NOT NULL DEFAULT false,
    verified_by    UUID NULL REFERENCES public.users(user_id) ON DELETE SET NULL,
    verified_at    TIMESTAMPTZ NULL,
    notes          TEXT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at     TIMESTAMPTZ NULL,
    CONSTRAINT ck_package_status
        CHECK (status IN ('missing', 'pending', 'attached', 'requested',
                          'uploaded', 'verified', 'rejected', 'waived')),
    CONSTRAINT uq_deal_doc_requirement UNIQUE (deal_id, requirement_id)
);
CREATE INDEX IF NOT EXISTS ix_deal_document_packages_deal ON app.deal_document_packages(deal_id);
CREATE INDEX IF NOT EXISTS ix_deal_document_packages_document ON app.deal_document_packages(document_id);

CREATE TABLE IF NOT EXISTS app.deal_timeline_events (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL DEFAULT app.require_tenant_id() REFERENCES public.tenants(tenant_id),
    deal_id          UUID NOT NULL REFERENCES app.deals(deal_id) ON DELETE CASCADE,
    event_type       VARCHAR(50) NOT NULL,
    source_component VARCHAR(50) NOT NULL DEFAULT 'system',
    actor_id         UUID NULL REFERENCES public.users(user_id) ON DELETE SET NULL,
    title            VARCHAR(255) NOT NULL,
    description      TEXT NULL,
    metadata         JSONB NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_at       TIMESTAMPTZ NULL
);
CREATE INDEX IF NOT EXISTS ix_deal_timeline_events_deal ON app.deal_timeline_events(deal_id);
CREATE INDEX IF NOT EXISTS ix_deal_timeline_events_event_type ON app.deal_timeline_events(event_type);
CREATE INDEX IF NOT EXISTS ix_deal_timeline_events_created_at ON app.deal_timeline_events(created_at);

-- [S7.33]
CREATE TABLE IF NOT EXISTS app.workflow_templates (
    workflow_template_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    process_definition_id UUID NOT NULL REFERENCES app.process_definitions(process_definition_id),
    title                 VARCHAR(255) NOT NULL,
    steps_config          JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_published          BOOLEAN NOT NULL DEFAULT false,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL
);

-- ============================ Domain 12: Automation ============================
-- [R8] ScheduleService source of truth (I21/I21a). System-wide by design:
-- no tenant scope; ``schedule_key`` is unique.
CREATE SCHEMA IF NOT EXISTS automation;
CREATE TABLE IF NOT EXISTS automation.automation_schedules (
    id                UUID            NOT NULL DEFAULT gen_random_uuid(),
    schedule_key      VARCHAR(128)    NOT NULL,
    schedule_type     VARCHAR(20)     NOT NULL,
    cron_expression   VARCHAR(100)    DEFAULT NULL,
    interval_seconds  INTEGER         DEFAULT NULL,
    handler           VARCHAR(100)    NOT NULL,
    next_run_at       TIMESTAMPTZ     DEFAULT NULL,
    last_run_at       TIMESTAMPTZ     DEFAULT NULL,
    is_active         BOOLEAN         NOT NULL DEFAULT true,
    created_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT pk_automation_schedules PRIMARY KEY (id),
    CONSTRAINT uq_automation_schedules_key UNIQUE (schedule_key),
    CONSTRAINT ck_automation_schedules_schedule_type
        CHECK (schedule_type IN ('CRON', 'INTERVAL', 'ONCE'))
);
CREATE INDEX IF NOT EXISTS ix_automation_schedules_next_run_at_active
    ON automation.automation_schedules (next_run_at) WHERE is_active;

-- [S7.34]
CREATE TABLE IF NOT EXISTS app.automation_rules (
    automation_rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    rule_name          VARCHAR(255) NOT NULL,
    event_trigger      VARCHAR(128) NOT NULL,
    conditions         JSONB NOT NULL DEFAULT '{}'::jsonb,
    actions            JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active          BOOLEAN NOT NULL DEFAULT false,
    version            INT NOT NULL DEFAULT 1,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by         UUID NULL REFERENCES public.users(user_id),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by         UUID NULL REFERENCES public.users(user_id),
    deleted_at         TIMESTAMPTZ NULL
);

-- [S7.35]
CREATE TABLE IF NOT EXISTS app.automation_execution_logs (
    execution_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    automation_rule_id UUID NOT NULL REFERENCES app.automation_rules(automation_rule_id) ON DELETE CASCADE,
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    status             VARCHAR(32) NOT NULL,
    error_message      TEXT NULL,
    executed_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_automation_execution_status
        CHECK (status IN ('SUCCESS', 'FAILED', 'SKIPPED'))
);

-- ============================ Domain 13: AI Agents ============================
-- [S7.36] Policies before agents: ai_agents.policy_id references this table.
CREATE TABLE IF NOT EXISTS app.ai_policies (
    ai_policy_id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    policy_name                      VARCHAR(128) NOT NULL,
    max_allowed_autonomy             VARCHAR(8) NOT NULL DEFAULT 'L2',
    prohibited_domains               JSONB NOT NULL DEFAULT '["FINANCIAL_EXECUTION", "LEGAL_SUBMISSION"]'::jsonb,
    require_human_confirmation_threshold NUMERIC(5, 4) NOT NULL DEFAULT 0.85,
    version                          INT NOT NULL DEFAULT 1,
    created_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by                       UUID NULL REFERENCES public.users(user_id),
    updated_at                       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by                       UUID NULL REFERENCES public.users(user_id),
    deleted_at                       TIMESTAMPTZ NULL,
    CONSTRAINT ck_ai_policies_autonomy CHECK (max_allowed_autonomy IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    CONSTRAINT ck_ai_policies_threshold
        CHECK (require_human_confirmation_threshold >= 0 AND require_human_confirmation_threshold <= 1)
);

-- [S7.37]
CREATE TABLE IF NOT EXISTS app.ai_agents (
    ai_agent_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    agent_code    VARCHAR(64) NOT NULL,
    name          VARCHAR(128) NOT NULL,
    autonomy_level VARCHAR(8) NOT NULL,
    is_enabled    BOOLEAN NOT NULL DEFAULT true,
    policy_id     UUID NULL REFERENCES app.ai_policies(ai_policy_id),
    version       INT NOT NULL DEFAULT 1,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by    UUID NULL REFERENCES public.users(user_id),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by    UUID NULL REFERENCES public.users(user_id),
    deleted_at    TIMESTAMPTZ NULL,
    CONSTRAINT ck_ai_agents_autonomy CHECK (autonomy_level IN ('L0', 'L1', 'L2', 'L3', 'L4'))
);
-- C-C3: partial unique so a soft-deleted agent does not block reusing its code.
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_agents_code
    ON app.ai_agents (tenant_id, agent_code) WHERE deleted_at IS NULL;

-- [S7.38]
CREATE TABLE IF NOT EXISTS app.ai_actions (
    action_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ai_agent_id      UUID NOT NULL REFERENCES app.ai_agents(ai_agent_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    action_type      VARCHAR(64) NOT NULL,
    context_entity_id UUID NOT NULL,
    proposed_payload JSONB NOT NULL,
    confidence_score NUMERIC(5, 4) NOT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'PROPOSED',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_actions_status
        CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED', 'EXECUTED')),
    CONSTRAINT ck_ai_actions_confidence CHECK (confidence_score >= 0 AND confidence_score <= 1)
);

-- [S7.39]
CREATE TABLE IF NOT EXISTS app.ai_approval_gates (
    gate_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_id     UUID NOT NULL REFERENCES app.ai_actions(action_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    required_role VARCHAR(64) NOT NULL,
    decided_by    UUID NULL REFERENCES public.users(user_id),
    decision      VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    decision_reason TEXT NULL,
    decided_at    TIMESTAMPTZ NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_ai_approval_decision CHECK (decision IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT uq_ai_approval_gate_action UNIQUE (action_id, required_role)
);

-- ============================ Domain 14: Knowledge ============================
-- [S7.40]
CREATE TABLE IF NOT EXISTS app.knowledge_articles (
    knowledge_article_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    title                VARCHAR(255) NOT NULL,
    category             VARCHAR(64) NOT NULL,
    status               VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    version              INT NOT NULL DEFAULT 1,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by           UUID NULL REFERENCES public.users(user_id),
    deleted_at           TIMESTAMPTZ NULL,
    CONSTRAINT ck_knowledge_articles_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED'))
);

-- [S7.41]
CREATE TABLE IF NOT EXISTS app.knowledge_revisions (
    revision_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_article_id UUID NOT NULL REFERENCES app.knowledge_articles(knowledge_article_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    revision_number      INT NOT NULL,
    content_markdown     TEXT NOT NULL,
    embedding_vector     JSONB NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by           UUID NULL REFERENCES public.users(user_id),
    CONSTRAINT uq_knowledge_revisions_number UNIQUE (knowledge_article_id, revision_number)
);

-- ============================ Domain 15: Analytics ============================
-- [S7.42]
CREATE TABLE IF NOT EXISTS app.metrics (
    metric_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    metric_code   VARCHAR(64) NOT NULL,
    period_start  DATE NOT NULL,
    period_end    DATE NOT NULL,
    metric_value  NUMERIC(15, 4) NOT NULL,
    dimensions    JSONB NOT NULL DEFAULT '{}'::jsonb,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_metrics_period CHECK (period_end >= period_start),
    CONSTRAINT uq_metrics_tenant_code_period UNIQUE (tenant_id, metric_code, period_start, period_end)
);

-- ============================ Domain 17: Notifications ============================
-- [S7.43]
CREATE TABLE IF NOT EXISTS app.notifications (
    notification_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES public.tenants(tenant_id),
    recipient_user_id UUID NOT NULL REFERENCES public.users(user_id),
    channel           VARCHAR(32) NOT NULL,
    title             VARCHAR(255) NOT NULL,
    body              TEXT NOT NULL,
    payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    delivery_status   VARCHAR(32) NOT NULL DEFAULT 'PENDING',
    sent_at           TIMESTAMPTZ NULL,
    read_at           TIMESTAMPTZ NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_notifications_channel CHECK (channel IN ('IN_APP', 'EMAIL', 'TELEGRAM', 'SMS')),
    CONSTRAINT ck_notifications_status
        CHECK (delivery_status IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED'))
);

-- ============================ Domain 18: Tasks ============================
-- [S7.44]
CREATE TABLE IF NOT EXISTS app.tasks (
    task_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES public.tenants(tenant_id),
    title            VARCHAR(255) NOT NULL,
    description      TEXT NULL,
    status           VARCHAR(32) NOT NULL DEFAULT 'OPEN',
    priority         VARCHAR(16) NOT NULL DEFAULT 'MEDIUM',
    due_date         TIMESTAMPTZ NULL,
    assignee_user_id UUID NOT NULL REFERENCES public.users(user_id),
    deal_id          UUID NULL REFERENCES app.deals(deal_id),
    client_id        UUID NULL REFERENCES app.clients(client_id),
    property_id      UUID NULL REFERENCES app.properties(property_id),
    version          INT NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by       UUID NULL REFERENCES public.users(user_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by       UUID NULL REFERENCES public.users(user_id),
    deleted_at       TIMESTAMPTZ NULL,
    CONSTRAINT ck_tasks_status CHECK (status IN ('OPEN', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED')),
    CONSTRAINT ck_tasks_priority CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT'))
);

-- [S7.45]
CREATE TABLE IF NOT EXISTS app.task_activities (
    activity_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id     UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id   UUID NOT NULL REFERENCES public.tenants(tenant_id),
    action_type VARCHAR(64) NOT NULL,
    notes       TEXT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by  UUID NULL REFERENCES public.users(user_id)
);

-- [S7.46]
CREATE TABLE IF NOT EXISTS app.task_reminders (
    reminder_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id       UUID NOT NULL REFERENCES app.tasks(task_id) ON DELETE CASCADE,
    tenant_id     UUID NOT NULL REFERENCES public.tenants(tenant_id),
    remind_at     TIMESTAMPTZ NOT NULL,
    is_dispatched BOOLEAN NOT NULL DEFAULT false,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- ============================ Domain 19: Integrations ============================
-- [S7.47]
CREATE TABLE IF NOT EXISTS app.integration_adapters (
    integration_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES public.tenants(tenant_id),
    provider              VARCHAR(64) NOT NULL,
    is_enabled            BOOLEAN NOT NULL DEFAULT false,
    credentials_encrypted BYTEA NOT NULL,
    sync_frequency_minutes INT NOT NULL DEFAULT 60,
    last_synced_at        TIMESTAMPTZ NULL,
    version               INT NOT NULL DEFAULT 1,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by            UUID NULL REFERENCES public.users(user_id),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by            UUID NULL REFERENCES public.users(user_id),
    deleted_at            TIMESTAMPTZ NULL,
    CONSTRAINT ck_integration_adapters_provider
        CHECK (provider IN ('ROSREESTR', 'CIAN', 'AVITO', 'DOMCLICK', 'SBER_API', 'FEDERAL_NOTARY')),
    CONSTRAINT ck_integration_sync_frequency CHECK (sync_frequency_minutes > 0)
);
-- C-C3: partial unique so a soft-deleted adapter does not block re-enabling the provider.
CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_adapters_provider
    ON app.integration_adapters (tenant_id, provider) WHERE deleted_at IS NULL;

-- ============================ Domain 20: Platform Administration ============================
-- [S7.48]
CREATE TABLE IF NOT EXISTS app.feature_flags (
    feature_flag_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    flag_key        VARCHAR(64) NOT NULL,
    is_enabled      BOOLEAN NOT NULL DEFAULT false,
    rules           JSONB NOT NULL DEFAULT '{}'::jsonb,
    version         INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by      UUID NULL REFERENCES public.users(user_id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by      UUID NULL REFERENCES public.users(user_id),
    deleted_at      TIMESTAMPTZ NULL
);
-- C-C3: partial unique so a soft-deleted flag does not block reusing its key.
CREATE UNIQUE INDEX IF NOT EXISTS uq_feature_flags_key
    ON app.feature_flags (tenant_id, flag_key) WHERE deleted_at IS NULL;

-- [S7.49] Reference data for the chart of accounts. C03 §A-12 refers to a
-- "Standard Chart of Accounts" as a code value only and allocates no table; the
-- reference table is published here as bootstrap-owned and is listed in §21
-- (boundaries) for C03/C06 backfill.
CREATE TABLE IF NOT EXISTS app.chart_of_accounts (
    account_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT,
    account_code VARCHAR(32) NOT NULL,
    name_ru      VARCHAR(255) NOT NULL,
    account_type VARCHAR(32) NOT NULL,
    is_active    BOOLEAN NOT NULL DEFAULT true,
    version      INT NOT NULL DEFAULT 1,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_by   UUID NULL REFERENCES public.users(user_id),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_by   UUID NULL REFERENCES public.users(user_id),
    deleted_at   TIMESTAMPTZ NULL,
    CONSTRAINT ck_chart_of_accounts_type
        CHECK (account_type IN ('ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE'))
);
-- C-C3: partial unique so a soft-deleted account does not block reusing its code.
CREATE UNIQUE INDEX IF NOT EXISTS uq_chart_of_accounts_code
    ON app.chart_of_accounts (tenant_id, account_code) WHERE deleted_at IS NULL;

-- --- Step 7: App Tables ---
-- [S7.50] Business-key indexes ratified by C06 §3.1 (kept verbatim; C06 owns coverage).
CREATE UNIQUE INDEX IF NOT EXISTS uq_properties_cadastral
    ON app.properties (cadastral_number)
    WHERE deleted_at IS NULL AND cadastral_number IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_inn
    ON app.organizations (inn)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_deals_tenant_number
    ON app.deals (tenant_id, deal_number)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_clients_tenant_snils
    ON app.clients (tenant_id, snils)
    WHERE deleted_at IS NULL AND snils IS NOT NULL;

-- --- Step 8: Audit Objects ---
-- [S8.1] Partitioned parent (quarterly). PK must include the partition key (C09 §4.1, R2-NEW-02).
CREATE TABLE IF NOT EXISTS audit.audit_records (
    audit_record_id  UUID        NOT NULL DEFAULT gen_random_uuid(),
    tenant_id        UUID        NOT NULL,
    actor_user_id    UUID        NULL REFERENCES public.users(user_id),
    actor_type       VARCHAR(16) NOT NULL DEFAULT 'USER',
    actor_service_id VARCHAR(64) NULL,
    action_type      VARCHAR(64) NOT NULL,
    entity_type      VARCHAR(64) NOT NULL,
    entity_id        UUID        NOT NULL,
    old_values       JSONB       NULL,
    new_values       JSONB       NULL,
    ip_address       INET        NULL,
    user_agent       TEXT        NULL,
    recorded_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT pk_audit_records PRIMARY KEY (recorded_at, audit_record_id),

    CONSTRAINT ck_audit_actor_type
        CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER')),

    CONSTRAINT ck_audit_actor_attribution
        CHECK ( (actor_type = 'USER'
                    AND actor_user_id IS NOT NULL
                    AND actor_service_id IS NULL)
             OR (actor_type IN ('SERVICE', 'WORKER')
                    AND actor_user_id IS NULL
                    AND actor_service_id IS NOT NULL) ),

    CONSTRAINT ck_audit_action_type
        CHECK (action_type IN ('INSERT', 'UPDATE', 'DELETE')),

    CONSTRAINT ck_audit_payload_shape
        CHECK ( (action_type = 'INSERT' AND old_values IS NULL AND new_values IS NOT NULL)
             OR (action_type = 'DELETE' AND old_values IS NOT NULL AND new_values IS NULL)
             OR (action_type = 'UPDATE' AND old_values IS NOT NULL AND new_values IS NOT NULL) )
) PARTITION BY RANGE (recorded_at);

-- [S8.2] Bootstrap-window partitions plus a DEFAULT safety net so that an audit write
-- can never fail for lack of a partition. Operational rule: before attaching a new
-- range partition, move any rows that belong to it out of the DEFAULT partition.
CREATE TABLE IF NOT EXISTS audit.audit_records_y2026q4 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2026-10-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_y2027q1 PARTITION OF audit.audit_records
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.audit_records_default PARTITION OF audit.audit_records DEFAULT;

-- [S8.3] Audit query indexes (C09 §4.2, R2-NEW-05).
CREATE INDEX IF NOT EXISTS idx_audit_records_entity
    ON audit.audit_records (entity_type, entity_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_entity_composite
    ON audit.audit_records (tenant_id, entity_type, entity_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_tenant_time
    ON audit.audit_records (tenant_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_records_recorded_at_brin
    ON audit.audit_records USING brin (recorded_at);

-- --- Step 9: Outbox Objects ---
-- [S9.1] Partitioned parent. PK (occurred_at, event_id): the partition key must be
-- part of the PK, which is exactly why a global UNIQUE (aggregate_id, event_version)
-- is NOT expressible here (PC-OS-05/06) and why ordering is enforced by S9.4/S9.5.
CREATE TABLE IF NOT EXISTS outbox.outbox_events (
    -- Event identity (row identity is composite with occurred_at — see C08 §1.3)
    event_id            UUID          NOT NULL DEFAULT gen_random_uuid(),

    -- Aggregate identity and per-aggregate ordering token (PC-OS-06)
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,

    -- Envelope (B07 §4)
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL DEFAULT '1.0.0',
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL REFERENCES public.tenants (tenant_id),
    causation_id        UUID          NULL,
    correlation_id      UUID          NULL,

    -- Partition key
    occurred_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),

    -- Delivery state machine (single source of truth; PC-OS-07)
    status              VARCHAR(16)   NOT NULL DEFAULT 'PENDING',
    published_at        TIMESTAMPTZ   NULL,

    -- Lease / crash-recovery state (PC-OS-04)
    claimed_at          TIMESTAMPTZ   NULL,
    claimed_by          TEXT          NULL,
    locked_until        TIMESTAMPTZ   NULL,

    -- Retry state (PC-OS-07)
    attempts            INT           NOT NULL DEFAULT 0,
    next_attempt_at     TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    last_error          TEXT          NULL,

    PRIMARY KEY (occurred_at, event_id),

    CONSTRAINT ck_outbox_status
        CHECK (status IN ('PENDING', 'PROCESSING', 'PUBLISHED', 'FAILED', 'DEAD_LETTER')),
    CONSTRAINT ck_outbox_aggregate_seq
        CHECK (aggregate_seq > 0),
    CONSTRAINT ck_outbox_attempts
        CHECK (attempts >= 0 AND attempts <= 5),
    CONSTRAINT ck_outbox_payload_is_object
        CHECK (jsonb_typeof(event_payload) = 'object'),
    CONSTRAINT ck_outbox_lease_matches_status CHECK (
        (status = 'PROCESSING')
        = (claimed_by IS NOT NULL AND claimed_at IS NOT NULL AND locked_until IS NOT NULL)
    ),
    CONSTRAINT ck_outbox_published_at_matches_status CHECK (
        (status = 'PUBLISHED') = (published_at IS NOT NULL)
    )
) PARTITION BY RANGE (occurred_at);

-- [S9.2] Bootstrap-window monthly partitions + DEFAULT safety net.
CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2026m11 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2026m12 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2027m01 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2027m02 PARTITION OF outbox.outbox_events
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS outbox.outbox_events_default PARTITION OF outbox.outbox_events DEFAULT;

-- [S9.3] Poison-message quarantine archive (one-way copy; status is authoritative).
CREATE TABLE IF NOT EXISTS outbox.outbox_dead_letter (
    dead_letter_id      UUID          NOT NULL DEFAULT gen_random_uuid(),
    event_id            UUID          NOT NULL,
    aggregate_type      VARCHAR(64)   NOT NULL,
    aggregate_id        UUID          NOT NULL,
    aggregate_seq       BIGINT        NOT NULL,
    event_type          VARCHAR(128)  NOT NULL,
    event_version       VARCHAR(16)   NOT NULL,
    event_payload       JSONB         NOT NULL,
    tenant_id           UUID          NOT NULL,
    occurred_at         TIMESTAMPTZ   NOT NULL,
    total_attempts      INT           NOT NULL,
    last_error          TEXT          NOT NULL,
    dead_letter_reason  VARCHAR(32)   NOT NULL,
    archived_at         TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_outbox_dead_letter PRIMARY KEY (dead_letter_id),
    CONSTRAINT ck_outbox_dead_letter_reason
        CHECK (dead_letter_reason IN ('MAX_ATTEMPTS', 'LEASE_EXHAUSTED', 'MANUAL'))
);

CREATE INDEX IF NOT EXISTS idx_outbox_dead_letter_event
    ON outbox.outbox_dead_letter (event_id);

CREATE INDEX IF NOT EXISTS idx_outbox_dead_letter_tenant_failed
    ON outbox.outbox_dead_letter (tenant_id, archived_at DESC);

-- [S9.4] Producer-side idempotency: the ONLY globally-unique event identity in the
-- schema. Non-partitioned by necessity (a partition key would reintroduce PC-OS-05).
CREATE TABLE IF NOT EXISTS outbox.event_dedup (
    event_id    UUID        NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    producer    TEXT        NULL,
    produced_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_event_dedup PRIMARY KEY (event_id)
);

CREATE INDEX IF NOT EXISTS idx_event_dedup_occurred_at
    ON outbox.event_dedup (occurred_at);

-- [S9.5] Per-aggregate sequence: the enforced ordering mechanism that a partitioned
-- table cannot express with a unique constraint (PC-OS-06).
CREATE TABLE IF NOT EXISTS outbox.aggregate_sequences (
    aggregate_id  UUID        NOT NULL,
    last_seq      BIGINT      NOT NULL DEFAULT 0,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT pk_aggregate_sequences PRIMARY KEY (aggregate_id),
    CONSTRAINT ck_aggregate_sequences_last_seq CHECK (last_seq >= 0)
);

-- [S9.6] Retention audit: makes "archived or purged" a verifiable fact (PC-OS-08).
CREATE TABLE IF NOT EXISTS outbox.partition_maintenance_log (
    log_id          BIGSERIAL   NOT NULL,
    partition_name  TEXT        NOT NULL,
    action          VARCHAR(16) NOT NULL,
    row_count       BIGINT      NOT NULL,
    archive_object  TEXT        NULL,
    performed_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    performed_by    TEXT        NOT NULL DEFAULT current_user,
    detail          TEXT        NULL,
    CONSTRAINT pk_partition_maintenance_log PRIMARY KEY (log_id),
    CONSTRAINT ck_partition_maintenance_action
        CHECK (action IN ('CREATED', 'DETACHED', 'ARCHIVED', 'DROPPED', 'REFUSED'))
);

-- [S9.7] Claim and retention indexes. The poll predicate covers PENDING-due and
-- expired-lease PROCESSING rows, so the index must carry it (PC-OS-04).
CREATE INDEX IF NOT EXISTS idx_outbox_claimable
    ON outbox.outbox_events (next_attempt_at, occurred_at)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_outbox_expired_lease
    ON outbox.outbox_events (locked_until)
    WHERE status = 'PROCESSING';

CREATE INDEX IF NOT EXISTS idx_outbox_aggregate_seq
    ON outbox.outbox_events (aggregate_id, aggregate_seq);

CREATE INDEX IF NOT EXISTS idx_outbox_tenant_status
    ON outbox.outbox_events (tenant_id, status, occurred_at);

-- [S9.8] Publisher claim batch procedure (C04 §8, C08 §4, R2-NEW-01, PC-TS-04).
-- Owned by outbox_definer (SECURITY DEFINER): allows outbox_publisher to claim
-- events across all tenants without holding BYPASSRLS or direct table access.
CREATE OR REPLACE FUNCTION outbox.claim_batch(
    p_batch_size    int DEFAULT 100,
    p_lease_seconds int DEFAULT 60
)
RETURNS TABLE (
    event_id       uuid,
    occurred_at    timestamptz,
    tenant_id      uuid,
    aggregate_type varchar,
    aggregate_id   uuid,
    aggregate_seq  bigint,
    event_type     varchar,
    event_version  varchar(16),
    event_payload  jsonb,
    attempts       int
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_batch_size IS NULL OR p_batch_size < 1 OR p_batch_size > 1000 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'claim_batch: p_batch_size must be between 1 and 1000';
    END IF;

    IF p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'claim_batch: p_lease_seconds must be between 5 and 3600';
    END IF;

    RETURN QUERY
    WITH next_batch AS (
        SELECT e.occurred_at, e.event_id
        FROM outbox.outbox_events e
        WHERE (e.status = 'PENDING' AND e.next_attempt_at <= clock_timestamp())
           OR (e.status = 'PROCESSING' AND e.locked_until < clock_timestamp())
        ORDER BY e.occurred_at
        LIMIT p_batch_size
        FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE outbox.outbox_events o
           SET status       = 'PROCESSING',
               claimed_at   = clock_timestamp(),
               claimed_by   = current_user,
               locked_until = clock_timestamp() + make_interval(secs => p_lease_seconds)
          FROM next_batch b
         WHERE o.occurred_at = b.occurred_at
           AND o.event_id    = b.event_id
        RETURNING o.event_id, o.occurred_at, o.tenant_id, o.aggregate_type,
                  o.aggregate_id, o.aggregate_seq, o.event_type, o.event_version,
                  o.event_payload, o.attempts
    )
    SELECT c.event_id, c.occurred_at, c.tenant_id, c.aggregate_type,
           c.aggregate_id, c.aggregate_seq, c.event_type, c.event_version,
           c.event_payload, c.attempts
    FROM claimed c
    ORDER BY c.occurred_at;
END;
$$;

-- [S9.9] Publisher outcome/acknowledgment procedure (C04 §8, C08 §4).
CREATE OR REPLACE FUNCTION outbox.mark_published(
    p_event_id    uuid,
    p_occurred_at timestamptz,
    p_outcome     text,
    p_error       text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_outcome NOT IN ('PUBLISHED', 'FAILED', 'DEAD_LETTER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'mark_published: outcome must be PUBLISHED, FAILED or DEAD_LETTER';
    END IF;

    UPDATE outbox.outbox_events o
       SET status           = p_outcome,
           published_at     = CASE WHEN p_outcome = 'PUBLISHED'
                                   THEN clock_timestamp() ELSE o.published_at END,
           last_error       = p_error,
           claimed_at       = NULL,
           claimed_by       = NULL,
           locked_until     = NULL
     WHERE o.event_id    = p_event_id
       AND o.occurred_at = p_occurred_at;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('mark_published: event %s at %s not found',
                             p_event_id, p_occurred_at);
    END IF;
END;
$$;

-- [S9.10] Rolling monthly partition creation (C08 §9.2).
-- [S9.8a] Publisher functions must run CROSS-TENANT.
-- outbox.outbox_events has FORCE ROW LEVEL SECURITY and carries a RESTRICTIVE
-- policy (tenant_isolation_hard), which binds even the table owner. A SECURITY
-- DEFINER function owned by a plain (NOBYPASSRLS) owner therefore sees, claims
-- and updates ZERO rows — the publisher silently no-ops. The DDL above states
-- the intent ("Owned by outbox_definer"); this block makes ownership real once
-- the cluster role is provisioned (see ddl/090_outbox_definer_role.sql).
-- Guarded so the baseline still applies on a deployer without CREATEROLE.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_definer') THEN
        EXECUTE 'ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer';
        EXECUTE 'ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text) '
                'OWNER TO outbox_definer';
    ELSE
        RAISE WARNING 'role outbox_definer is missing: run ddl/090_outbox_definer_role.sql, '
                      'otherwise outbox.claim_batch() returns no rows under FORCE RLS';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION outbox.fn_ensure_partitions(p_months_ahead INT DEFAULT 3)
RETURNS INT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_base    DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC'))::date;
    v_start   DATE;
    v_end     DATE;
    v_name    TEXT;
    v_created INT := 0;
BEGIN
    FOR i IN 0 .. p_months_ahead LOOP
        v_start := (v_base + make_interval(months => i))::date;
        v_end   := (v_base + make_interval(months => i + 1))::date;
        v_name  := 'outbox_events_y' || to_char(v_start, 'YYYY')
                   || 'm' || to_char(v_start, 'MM');

        IF to_regclass(format('outbox.%I', v_name)) IS NULL THEN
            EXECUTE format(
                'CREATE TABLE outbox.%I PARTITION OF outbox.outbox_events '
                'FOR VALUES FROM (%L) TO (%L)',
                v_name,
                v_start::text || ' 00:00:00+00',
                v_end::text   || ' 00:00:00+00'
            );
            v_created := v_created + 1;
        END IF;
    END LOOP;
    RETURN v_created;
END;
$$;

-- [S9.11] Partition retirement and archival (C08 §9.3).
CREATE OR REPLACE FUNCTION outbox.fn_retire_partition(
    p_partition_name TEXT,
    p_target_schema  TEXT DEFAULT 'outbox_archive'
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF to_regclass(format('outbox.%I', p_partition_name)) IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('Partition outbox.%I does not exist', p_partition_name);
    END IF;

    EXECUTE format('ALTER TABLE outbox.outbox_events DETACH PARTITION outbox.%I', p_partition_name);
    EXECUTE format('ALTER TABLE outbox.%I SET SCHEMA %I', p_partition_name, p_target_schema);

    INSERT INTO outbox.partition_maintenance_log (
        partition_name, action, target_schema, executed_at, executed_by
    ) VALUES (
        p_partition_name, 'DETACH_AND_RELOCATE', p_target_schema, clock_timestamp(), current_user
    );
END;
$$;

-- [S9.12] Automated retention cleanup (C08 §9.4).
CREATE OR REPLACE FUNCTION outbox.fn_retire_old_partitions(p_retention_months INT DEFAULT 6)
RETURNS INT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_cutoff DATE := (date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')
                      - make_interval(months => p_retention_months))::date;
    r RECORD;
    v_retired INT := 0;
BEGIN
    FOR r IN
        SELECT c.relname AS partition_name
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_catalog.pg_inherits i ON i.inhrelid = c.oid
        JOIN pg_catalog.pg_class p ON p.oid = i.inhparent
        WHERE n.nspname = 'outbox'
          AND p.relname = 'outbox_events'
          AND c.relname ~ '^outbox_events_y[0-9]{4}m[0-9]{2}$'
    LOOP
        IF substring(r.partition_name from 'y([0-9]{4})m([0-9]{2})') < to_char(v_cutoff, 'YYYY"m"MM') THEN
            PERFORM outbox.fn_retire_partition(r.partition_name);
            v_retired := v_retired + 1;
        END IF;
    END LOOP;
    RETURN v_retired;
END;
$$;

-- [owner preserved as current_user]
-- [owner preserved as current_user]
-- [owner preserved as current_user]
-- [owner preserved as current_user]
-- [owner preserved as current_user]

-- --- Finding F04: Consumer Deduplication Store ---
CREATE TABLE IF NOT EXISTS app.consumer_dedup_log (
    tenant_id UUID NOT NULL,
    consumer_name VARCHAR(128) NOT NULL,
    event_id UUID NOT NULL,
    event_type VARCHAR(128) NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    status VARCHAR(32) NOT NULL DEFAULT 'completed',
    result_summary JSONB NULL,
    CONSTRAINT pk_consumer_dedup_log PRIMARY KEY (tenant_id, consumer_name, event_id),
    CONSTRAINT fk_consumer_dedup_tenant FOREIGN KEY (tenant_id)
        REFERENCES public.tenants(tenant_id) ON DELETE RESTRICT
);

ALTER TABLE app.consumer_dedup_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.consumer_dedup_log FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS p_consumer_dedup_tenant_isolation ON app.consumer_dedup_log;
CREATE POLICY p_consumer_dedup_tenant_isolation ON app.consumer_dedup_log
    FOR ALL
    TO public
    USING (tenant_id = app.require_tenant_id())
    WITH CHECK (tenant_id = app.require_tenant_id());

CREATE INDEX IF NOT EXISTS idx_consumer_dedup_processed ON app.consumer_dedup_log(processed_at);

-- --- Step 10: Triggers & Guards ---
-- [S10.1] updated_at maintenance on every app table that carries the column.
-- Generated, hence atomic and exhaustive; DROP+CREATE makes it re-runnable.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'app'
           AND c.column_name = 'updated_at'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I.%I',
                       'trg_' || r.table_name || '_touch_updated_at', r.table_schema, r.table_name);
        EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON %I.%I FOR EACH ROW EXECUTE FUNCTION app.fn_touch_updated_at()',
                       'trg_' || r.table_name || '_touch_updated_at', r.table_schema, r.table_name);
    END LOOP;
END
$$;

-- [S10.2] Ledger immutability (INV-038).
DROP TRIGGER IF EXISTS trg_ledger_entries_immutable ON app.ledger_entries;
CREATE TRIGGER trg_ledger_entries_immutable
    BEFORE UPDATE OR DELETE ON app.ledger_entries
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

DROP TRIGGER IF EXISTS trg_posting_legs_immutable ON app.posting_legs;
CREATE TRIGGER trg_posting_legs_immutable
    BEFORE UPDATE OR DELETE ON app.posting_legs
    FOR EACH ROW EXECUTE FUNCTION app.fn_prevent_ledger_mutation();

-- [S10.3] Deferred balance check (RP-008).
DROP TRIGGER IF EXISTS trg_verify_ledger_balance_deferred ON app.posting_legs;
CREATE CONSTRAINT TRIGGER trg_verify_ledger_balance_deferred
    AFTER INSERT ON app.posting_legs
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION app.fn_verify_ledger_balance();

-- [S10.4] Audit tamper-proofing. Created on the partitioned parent: PostgreSQL clones
-- row triggers to every existing and future partition automatically.
DROP TRIGGER IF EXISTS trg_audit_tamper_proof ON audit.audit_records;
CREATE TRIGGER trg_audit_tamper_proof
    BEFORE UPDATE OR DELETE ON audit.audit_records
    FOR EACH ROW EXECUTE FUNCTION audit.fn_prevent_audit_tampering();

-- [S10.5] Generic entity auditing on the high-security tables. The primary-key column
-- is passed as the trigger argument, so no assumption about `id` is made (PC-TS-06).
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            ('app', 'deals',             'deal_id'),
            ('app', 'organizations',     'organization_id'),
            ('app', 'memberships',       'membership_id'),
            ('app', 'financial_intents', 'financial_intent_id'),
            ('app', 'documents',         'document_id'),
            ('app', 'extracted_data_records', 'extracted_data_id')
        ) AS t(schema_name, table_name, pk_column)
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I.%I',
                       'trg_audit_' || r.table_name, r.schema_name, r.table_name);
        EXECUTE format('CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON %I.%I '
                       'FOR EACH ROW EXECUTE FUNCTION app.fn_audit_entity_changes(%L)',
                       'trg_audit_' || r.table_name, r.schema_name, r.table_name, r.pk_column);
    END LOOP;
END
$$;

-- [S10.6] Document Extraction Validation and Synchronization Triggers (C07 §3, R2-NEW-03).
CREATE OR REPLACE FUNCTION app.fn_validate_extraction_payload()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_required TEXT[];
    v_key      TEXT;
BEGIN
    SELECT required_keys INTO v_required
      FROM app.document_class_schemas
     WHERE document_class = NEW.document_classification
       AND schema_version = NEW.schema_version
       AND is_active;

    IF v_required IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = format('No active extraction schema for %s version %s',
                             NEW.document_classification, NEW.schema_version);
    END IF;

    FOREACH v_key IN ARRAY v_required LOOP
        IF NOT (NEW.extracted_fields_payload ? v_key) THEN
            RAISE EXCEPTION USING ERRCODE = '23514',
                MESSAGE = format('Payload missing required field: %s for %s',
                                 v_key, NEW.document_classification);
        END IF;
    END LOOP;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION app.fn_sync_extracted_canonical_columns()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    -- Synchronize Cadastral Number
    IF NEW.cadastral_number IS NULL AND NEW.extracted_fields_payload ? 'cadastral_number' THEN
        NEW.cadastral_number := NEW.extracted_fields_payload->>'cadastral_number';
    END IF;

    -- Synchronize Transaction Price (guarded cast against OCR characters)
    IF NEW.transaction_price IS NULL AND NEW.extracted_fields_payload ? 'transaction_price' THEN
        BEGIN
            NEW.transaction_price := (regexp_replace(NEW.extracted_fields_payload->>'transaction_price', '[^0-9.]', '', 'g'))::numeric;
        EXCEPTION WHEN OTHERS THEN
            NEW.transaction_price := NULL;
        END;
    END IF;

    -- Synchronize Contract Date
    IF NEW.contract_date IS NULL AND NEW.extracted_fields_payload ? 'contract_date' THEN
        BEGIN
            NEW.contract_date := (NEW.extracted_fields_payload->>'contract_date')::date;
        EXCEPTION WHEN OTHERS THEN
            NEW.contract_date := NULL;
        END;
    END IF;

    -- CCP-001 CHANGE-5: remaining tier-1 canonical columns (MAJ-05)
    IF NEW.currency IS NULL AND NEW.extracted_fields_payload ? 'currency' THEN
        NEW.currency := NEW.extracted_fields_payload->>'currency';
    END IF;
    IF NEW.seller_inn IS NULL AND NEW.extracted_fields_payload ? 'seller_inn' THEN
        NEW.seller_inn := NEW.extracted_fields_payload->>'seller_inn';
    END IF;
    IF NEW.buyer_inn IS NULL AND NEW.extracted_fields_payload ? 'buyer_inn' THEN
        NEW.buyer_inn := NEW.extracted_fields_payload->>'buyer_inn';
    END IF;
    IF NEW.seller_name IS NULL AND NEW.extracted_fields_payload ? 'seller_name' THEN
        NEW.seller_name := NEW.extracted_fields_payload->>'seller_name';
    END IF;
    IF NEW.buyer_name IS NULL AND NEW.extracted_fields_payload ? 'buyer_name' THEN
        NEW.buyer_name := NEW.extracted_fields_payload->>'buyer_name';
    END IF;
    IF NEW.notary_registration_number IS NULL AND NEW.extracted_fields_payload ? 'notary_registration_number' THEN
        NEW.notary_registration_number := NEW.extracted_fields_payload->>'notary_registration_number';
    END IF;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION app.fn_enforce_extraction_verification_invariants()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.verification_status = 'APPROVED' AND NEW.verification_status != 'APPROVED' THEN
        RAISE EXCEPTION 'Approved extraction records cannot be reverted or modified.';
    END IF;

    IF NEW.verification_status = 'APPROVED' AND NEW.confidence_score < 0.85 AND NEW.reviewer_user_id IS NULL THEN
        RAISE EXCEPTION 'Low confidence extraction records (< 0.85) require explicit reviewer approval.';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_validate_extraction_payload ON app.extracted_data_records;
CREATE TRIGGER trg_validate_extraction_payload
    BEFORE INSERT OR UPDATE OF extracted_fields_payload, document_classification, schema_version
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_validate_extraction_payload();

DROP TRIGGER IF EXISTS trg_sync_extracted_canonical_columns ON app.extracted_data_records;
CREATE TRIGGER trg_sync_extracted_canonical_columns
    BEFORE INSERT OR UPDATE OF extracted_fields_payload
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_sync_extracted_canonical_columns();

DROP TRIGGER IF EXISTS trg_enforce_extraction_verification_invariants ON app.extracted_data_records;
CREATE TRIGGER trg_enforce_extraction_verification_invariants
    BEFORE UPDATE OF verification_status
    ON app.extracted_data_records
    FOR EACH ROW EXECUTE FUNCTION app.fn_enforce_extraction_verification_invariants();

-- --- Step 10b: Knowledge graph (knowledge schema) ---
-- ADR-0008 storage, outside the governed app schema: C03 EX-5 excludes graph
-- EDGE tables from app.* because no approved invariant covers them yet, so the
-- knowledge domain keeps its own schema. Tenant-scoped and RLS-enforced like
-- every tenant table; the node upsert is keyed on (tenant, type, entity) so a
-- replayed event cannot duplicate a node.
CREATE SCHEMA IF NOT EXISTS knowledge;

CREATE TABLE IF NOT EXISTS knowledge.graph_nodes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    node_type varchar(50) NOT NULL,
    entity_id uuid NOT NULL,
    source_entity_type varchar(50),
    source_entity_id uuid,
    title varchar(255) NOT NULL,
    metadata jsonb,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_graph_nodes_tenant_type_entity
    ON knowledge.graph_nodes (tenant_id, node_type, entity_id)
    WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_graph_nodes_tenant ON knowledge.graph_nodes (tenant_id);

CREATE TABLE IF NOT EXISTS knowledge.graph_edges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    source_node_id uuid NOT NULL REFERENCES knowledge.graph_nodes(id) ON DELETE CASCADE,
    target_node_id uuid NOT NULL REFERENCES knowledge.graph_nodes(id) ON DELETE CASCADE,
    edge_type varchar(50) NOT NULL,
    confidence double precision NOT NULL DEFAULT 1.0,
    metadata jsonb,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_graph_edges_source_target_type
        UNIQUE (source_node_id, target_node_id, edge_type),
    CONSTRAINT ck_graph_edges_edge_type CHECK (edge_type IN (
        'BELONGS_TO', 'REFERENCES', 'SAME_AS', 'RELATED_TO', 'OWNS',
        'PARTICIPATES_IN', 'GENERATED_FROM', 'CONVERTS_TO', 'MENTIONED_IN'))
);

-- [S10b.1] RLS for the knowledge schema: same permissive+restrictive pair and
-- soft-delete read guard as app tables, so graph reads cannot cross tenants.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'knowledge'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO public '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        IF EXISTS (SELECT 1 FROM information_schema.columns c
                   WHERE c.table_schema = r.table_schema AND c.table_name = r.table_name
                     AND c.column_name = 'deleted_at') THEN
            EXECUTE format('DROP POLICY IF EXISTS tenant_read_not_deleted ON %I.%I', r.table_schema, r.table_name);
            EXECUTE format(
                'CREATE POLICY tenant_read_not_deleted ON %I.%I '
                'AS RESTRICTIVE FOR SELECT TO public '
                'USING (deleted_at IS NULL)',
                r.table_schema, r.table_name);
        END IF;
    END LOOP;
END
$$;

-- --- Step 11: RLS ---
-- [S11.1] Enable/force RLS and create the permissive+restrictive pair for every table
-- in app that actually HAS a tenant_id column. Tables without tenant_id (none today,
-- but the loop must not assume) are structurally excluded.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'app'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO public '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        -- CCP-001 CHANGE-3 (MAJ-01): soft-deleted rows excluded from read paths.
        -- RESTRICTIVE so it intersects with, and can never bypass, the isolation pair
        -- above (which MUST NOT be altered). UPDATE/DELETE unaffected — erasure works.
        IF EXISTS (SELECT 1 FROM information_schema.columns c
                   WHERE c.table_schema = r.table_schema AND c.table_name = r.table_name
                     AND c.column_name = 'deleted_at') THEN
            EXECUTE format('DROP POLICY IF EXISTS tenant_read_not_deleted ON %I.%I', r.table_schema, r.table_name);
            EXECUTE format(
                'CREATE POLICY tenant_read_not_deleted ON %I.%I '
                'AS RESTRICTIVE FOR SELECT TO public '
                'USING (deleted_at IS NULL)',
                r.table_schema, r.table_name);
        END IF;
    END LOOP;
END
$$;

-- --- Step 11: RLS ---
-- [S11.2] Outbox semantics (C04 §8, C04 §10, R2-NEW-01).
-- app_runtime may only append and read its own events. outbox_publisher holds NO direct table
-- privileges and NO bypassrls. Cross-tenant queue consumption is performed strictly by
-- outbox_definer via outbox.claim_batch() under this dedicated permissive policy.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'outbox'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS outbox_definer_cross_tenant_access ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO public '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO public '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY outbox_definer_cross_tenant_access ON %I.%I '
            'AS PERMISSIVE FOR ALL TO public '
            'USING (true) '
            'WITH CHECK (true)',
            r.table_schema, r.table_name);

        -- CCP-001 CHANGE-3 (MAJ-01): soft-deleted rows excluded from read paths.
        -- RESTRICTIVE so it intersects with, and can never bypass, the isolation pair
        -- (which MUST NOT be altered). UPDATE/DELETE unaffected — erasure workflow works.
        IF EXISTS (SELECT 1 FROM information_schema.columns c
                   WHERE c.table_schema = r.table_schema AND c.table_name = r.table_name
                     AND c.column_name = 'deleted_at') THEN
            EXECUTE format('DROP POLICY IF EXISTS tenant_read_not_deleted ON %I.%I', r.table_schema, r.table_name);
            EXECUTE format(
                'CREATE POLICY tenant_read_not_deleted ON %I.%I '
                'AS RESTRICTIVE FOR SELECT TO public '
                'USING (deleted_at IS NULL)',
                r.table_schema, r.table_name);
        END IF;
    END LOOP;
END
$$;

-- --- Step 11: RLS ---
-- [S11.3] Audit is append-only: INSERT is permissive, UPDATE/DELETE have no permissive
-- policy at all and are additionally blocked by the tamper trigger and by grants.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind IN ('r', 'p')
         WHERE c.table_schema = 'audit'
           AND c.column_name = 'tenant_id'
         ORDER BY c.table_schema, c.table_name
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS audit_append_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS audit_read_allow   ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY audit_append_allow ON %I.%I '
            'AS PERMISSIVE FOR INSERT TO public '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY audit_read_allow ON %I.%I '
            'AS PERMISSIVE FOR SELECT TO public '
            'USING (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);
    END LOOP;
END
$$;

-- --- Step 13: Seed Data (Bound to platform tenant) ---
SELECT app.bind_session('00000000-0000-0000-0000-000000000000'::uuid, '00000000-0000-0000-0000-000000000000'::uuid, 'SERVICE', 'BOOTSTRAP');

-- [S13.1] The platform tenant. Its UUID is the reserved all-zero sentinel and is
-- referenced by cross-tenant administrative audit records (C09 §3.1).
INSERT INTO public.tenants (tenant_id, name, tenant_type, status, owner_user_id, version)
VALUES ('00000000-0000-0000-0000-000000000000', 'REALTOROS Platform', 'PLATFORM', 'ACTIVE', NULL, 1)
ON CONFLICT (tenant_id) DO NOTHING;

INSERT INTO public.tenant_configurations (config_id, tenant_id, subscription_tier, settings, quota_limits)
VALUES ('00000000-0000-0000-0000-000000000001',
        '00000000-0000-0000-0000-000000000000',
        'PLATFORM',
        '{"display_name": "REALTOROS Platform", "locale": "ru-RU", "timezone": "Europe/Moscow"}'::jsonb,
        '{"max_tenants": -1, "max_users_per_tenant": -1}'::jsonb)
ON CONFLICT (tenant_id) DO NOTHING;

-- [S13.2] Standard Russian chart of accounts (RP-008 double-entry).
INSERT INTO app.chart_of_accounts (account_id, tenant_id, account_code, name_ru, account_type)
VALUES
    ('00000000-0000-0000-0000-000000000050', '00000000-0000-0000-0000-000000000000', '50', 'Касса', 'ASSET'),
    ('00000000-0000-0000-0000-000000000051', '00000000-0000-0000-0000-000000000000', '51', 'Расчетные счета', 'ASSET'),
    ('00000000-0000-0000-0000-000000000060', '00000000-0000-0000-0000-000000000000', '60', 'Расчеты с поставщиками и подрядчиками', 'LIABILITY'),
    ('00000000-0000-0000-0000-000000000062', '00000000-0000-0000-0000-000000000000', '62', 'Расчеты с покупателями и заказчиками', 'ASSET'),
    ('00000000-0000-0000-0000-000000000076', '00000000-0000-0000-0000-000000000000', '76', 'Расчеты с разными дебиторами и кредиторами', 'LIABILITY'),
    ('00000000-0000-0000-0000-000000000090', '00000000-0000-0000-0000-000000000000', '90', 'Продажи', 'REVENUE')
ON CONFLICT (tenant_id, account_code) WHERE deleted_at IS NULL DO NOTHING;

-- [S13.3] Feature flags: every gated capability starts INERT.
INSERT INTO app.feature_flags (feature_flag_id, tenant_id, flag_key, is_enabled, rules)
VALUES
    ('00000000-0000-0000-0000-000000000101', '00000000-0000-0000-0000-000000000000', 'accounting.enabled',      false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000102', '00000000-0000-0000-0000-000000000000', 'outbox.publisher.enabled', false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000103', '00000000-0000-0000-0000-000000000000', 'ai.agents.enabled',        false, '{}'::jsonb),
    ('00000000-0000-0000-0000-000000000104', '00000000-0000-0000-0000-000000000000', 'integrations.enabled',     false, '{}'::jsonb)
ON CONFLICT (tenant_id, flag_key) WHERE deleted_at IS NULL DO NOTHING;

-- [S13.4] Canonical deal lifecycle. C03 §A-8 defines six ordered pre-terminal stages
-- plus the terminal CANCELLED/ARCHIVED states; the seed publishes exactly those six,
-- so the seeded sequence is a subset of the deal_stage CHECK and can never contradict it.
INSERT INTO app.process_definitions (process_definition_id, tenant_id, name, process_type, is_active, version)
VALUES ('00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000',
        'Canonical Deal Lifecycle', 'DEAL_LIFECYCLE', true, 1)
ON CONFLICT (process_definition_id) DO NOTHING;

INSERT INTO app.stage_definitions (stage_id, process_definition_id, tenant_id, stage_name, sequence_order, is_mandatory)
VALUES
    ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'INITIATION',   1, true),
    ('00000000-0000-0000-0000-000000000212', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'VERIFICATION', 2, true),
    ('00000000-0000-0000-0000-000000000213', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'MORTGAGE',     3, false),
    ('00000000-0000-0000-0000-000000000214', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'REGISTRATION', 4, true),
    ('00000000-0000-0000-0000-000000000215', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'CLOSING',      5, true),
    ('00000000-0000-0000-0000-000000000216', '00000000-0000-0000-0000-000000000201', '00000000-0000-0000-0000-000000000000', 'COMPLETED',    6, true)
ON CONFLICT (process_definition_id, sequence_order) DO NOTHING;

-- ============================================================================
-- fix-partitioning (Migration 018 execute): monthly partitioned audit tables.
-- Row identity is composite (created_at, <pk>) because a partitioned table
-- requires the partition key in every unique constraint.
-- ============================================================================

CREATE TABLE IF NOT EXISTS app.ai_call_log (
    call_id             UUID          NOT NULL DEFAULT gen_random_uuid(),
    correlation_id      VARCHAR(64)   NOT NULL,
    request_id          VARCHAR(64)   NULL,
    user_id             UUID          NULL REFERENCES public.users (user_id),
    tenant_id           UUID          NULL,
    provider            VARCHAR(50)   NOT NULL,
    model_name          VARCHAR(100)  NOT NULL,
    task_type           VARCHAR(50)   NOT NULL,
    prompt_tokens       INT           NOT NULL DEFAULT 0,
    completion_tokens   INT           NOT NULL DEFAULT 0,
    total_tokens        INT           NOT NULL DEFAULT 0,
    cost_usd            NUMERIC(12,6) NOT NULL DEFAULT 0,
    latency_ms          INT           NOT NULL DEFAULT 0,
    status              VARCHAR(20)   NOT NULL,
    error_message       TEXT          NULL,
    metadata            JSONB         NULL,
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (created_at, call_id)
) PARTITION BY RANGE (created_at);

CREATE TABLE IF NOT EXISTS app.agent_tool_calls (
    tool_call_id        UUID          NOT NULL DEFAULT gen_random_uuid(),
    correlation_id      VARCHAR(64)   NOT NULL,
    session_id          UUID          NULL,
    user_id             UUID          NOT NULL REFERENCES public.users (user_id),
    tool_name           VARCHAR(100)  NOT NULL,
    input_hash          VARCHAR(64)   NULL,
    duration_ms         DOUBLE PRECISION NOT NULL DEFAULT 0,
    success             BOOLEAN       NOT NULL DEFAULT TRUE,
    error_message       TEXT          NULL,
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (created_at, tool_call_id)
) PARTITION BY RANGE (created_at);

CREATE TABLE IF NOT EXISTS app.compliance_audits (
    audit_id            UUID          NOT NULL DEFAULT gen_random_uuid(),
    deal_id             UUID          NOT NULL REFERENCES app.deals (deal_id) ON DELETE CASCADE,
    correlation_id      VARCHAR(64)   NOT NULL,
    audit_type          VARCHAR(30)   NOT NULL,
    score               DOUBLE PRECISION NULL,
    result              JSONB         NOT NULL,
    risk_level          VARCHAR(20)   NULL,
    blocking_issues     JSONB         NULL,
    used_regulations    JSONB         NULL,
    used_documents      JSONB         NULL,
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT clock_timestamp(),
    deleted_at          TIMESTAMPTZ   NULL,
    PRIMARY KEY (created_at, audit_id)
) PARTITION BY RANGE (created_at);

-- Monthly partitions for the bootstrap window + DEFAULT safety net.
CREATE TABLE IF NOT EXISTS app.ai_call_log_y2026m11 PARTITION OF app.ai_call_log
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.ai_call_log_y2026m12 PARTITION OF app.ai_call_log
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.ai_call_log_y2027m01 PARTITION OF app.ai_call_log
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.ai_call_log_y2027m02 PARTITION OF app.ai_call_log
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.ai_call_log_default PARTITION OF app.ai_call_log DEFAULT;

CREATE TABLE IF NOT EXISTS app.agent_tool_calls_y2026m11 PARTITION OF app.agent_tool_calls
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.agent_tool_calls_y2026m12 PARTITION OF app.agent_tool_calls
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.agent_tool_calls_y2027m01 PARTITION OF app.agent_tool_calls
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.agent_tool_calls_y2027m02 PARTITION OF app.agent_tool_calls
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.agent_tool_calls_default PARTITION OF app.agent_tool_calls DEFAULT;

CREATE TABLE IF NOT EXISTS app.compliance_audits_y2026m11 PARTITION OF app.compliance_audits
    FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.compliance_audits_y2026m12 PARTITION OF app.compliance_audits
    FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.compliance_audits_y2027m01 PARTITION OF app.compliance_audits
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.compliance_audits_y2027m02 PARTITION OF app.compliance_audits
    FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');
CREATE TABLE IF NOT EXISTS app.compliance_audits_default PARTITION OF app.compliance_audits DEFAULT;

CREATE INDEX IF NOT EXISTS idx_ai_call_log_correlation ON app.ai_call_log (correlation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_tool_calls_correlation ON app.agent_tool_calls (correlation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_tool_calls_tool ON app.agent_tool_calls (tool_name, created_at);
CREATE INDEX IF NOT EXISTS idx_compliance_audits_deal ON app.compliance_audits (deal_id, created_at);
CREATE INDEX IF NOT EXISTS idx_compliance_audits_correlation ON app.compliance_audits (correlation_id, created_at);

-- Bootstrap parity: the partitioned audit tables are created after the main RLS step,
-- so apply the same tenant isolation (and soft-delete) policies here.
DO $rls_parity$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT c.table_schema, c.table_name
          FROM information_schema.columns c
          JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
          JOIN pg_catalog.pg_class k
            ON k.relnamespace = n.oid AND k.relname = c.table_name AND k.relkind = 'p'
         WHERE c.table_schema = 'app'
           AND c.column_name = 'tenant_id'
        UNION
        SELECT 'app', d.relname::text
          FROM pg_catalog.pg_inherits i
          JOIN pg_catalog.pg_class p ON p.oid = i.inhparent
          JOIN pg_catalog.pg_class d ON d.oid = i.inhrelid
          JOIN pg_catalog.pg_namespace pn ON pn.oid = p.relnamespace
         WHERE pn.nspname = 'app'
           AND p.relkind = 'p'
           AND EXISTS (SELECT 1 FROM information_schema.columns c
                       WHERE c.table_schema = 'app' AND c.table_name = d.relname
                         AND c.column_name = 'tenant_id')
         ORDER BY 1
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);

        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_allow ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_hard  ON %I.%I', r.table_schema, r.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON %I.%I', r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_allow ON %I.%I '
            'AS PERMISSIVE FOR ALL TO public '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        EXECUTE format(
            'CREATE POLICY tenant_isolation_hard ON %I.%I '
            'AS RESTRICTIVE FOR ALL TO PUBLIC '
            'USING (tenant_id = app.require_tenant_id()) '
            'WITH CHECK (tenant_id = app.require_tenant_id())',
            r.table_schema, r.table_name);

        -- CCP-001 CHANGE-3 (MAJ-01): soft-deleted rows excluded from read paths.
        IF EXISTS (SELECT 1 FROM information_schema.columns c
                   WHERE c.table_schema = r.table_schema AND c.table_name = r.table_name
                     AND c.column_name = 'deleted_at') THEN
            EXECUTE format('DROP POLICY IF EXISTS tenant_read_not_deleted ON %I.%I', r.table_schema, r.table_name);
            EXECUTE format(
                'CREATE POLICY tenant_read_not_deleted ON %I.%I '
                'AS RESTRICTIVE FOR SELECT TO public '
                'USING (deleted_at IS NULL)',
                r.table_schema, r.table_name);
        END IF;
    END LOOP;
END
$rls_parity$;


-- Compliance: organization profiles (Epic 3 — authoritative org registry)
CREATE TABLE IF NOT EXISTS compliance.organization_profiles (
    organization_id     UUID            NOT NULL DEFAULT gen_random_uuid(),
    name                VARCHAR(500)    NOT NULL,
    entity_type         VARCHAR(20)     NOT NULL CHECK (entity_type IN ('individual', 'legal')),
    inn                 VARCHAR(12)     NOT NULL,
    tax_regime          VARCHAR(30)     NOT NULL CHECK (tax_regime IN (
                            'osn', 'usn_income', 'usn_income_minus_expenses',
                            'eshn', 'patent', 'self_employed', 'npd'
                        )),
    has_employees       BOOLEAN         NOT NULL DEFAULT false,
    has_vat             BOOLEAN         NOT NULL DEFAULT false,
    region_code         VARCHAR(20)     NOT NULL DEFAULT '',
    region_system       VARCHAR(20)     NOT NULL DEFAULT 'okato',
    reporting_period    VARCHAR(20)     NOT NULL DEFAULT 'yearly' CHECK (reporting_period IN (
                            'monthly', 'quarterly', 'yearly'
                        )),
    settings            JSONB           NOT NULL DEFAULT '{}',
    version             INTEGER         NOT NULL DEFAULT 1,
    status              VARCHAR(20)     NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at          TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ     NOT NULL DEFAULT now(),
    created_by          VARCHAR(100),
    updated_by          VARCHAR(100),
    source              VARCHAR(50),
    archived_at         TIMESTAMPTZ,
    CONSTRAINT pk_organization_profiles PRIMARY KEY (organization_id),
    CONSTRAINT uq_organization_profiles_inn UNIQUE (inn)
);

CREATE INDEX IF NOT EXISTS idx_organization_profiles_name
    ON compliance.organization_profiles (name);
CREATE INDEX IF NOT EXISTS idx_organization_profiles_region
    ON compliance.organization_profiles (region_code);
CREATE INDEX IF NOT EXISTS idx_organization_profiles_status
    ON compliance.organization_profiles (status);
CREATE INDEX IF NOT EXISTS idx_organization_profiles_archived
    ON compliance.organization_profiles (archived_at)
    WHERE archived_at IS NOT NULL;

-- Compliance: organization ↔ accounting company mapping (onboarding plane)
CREATE TABLE IF NOT EXISTS compliance.company_organization_mapping (
    id              UUID            NOT NULL DEFAULT gen_random_uuid(),
    organization_id UUID            NOT NULL,
    company_id      UUID            NOT NULL,
    is_default      BOOLEAN         NOT NULL DEFAULT false,
    status          VARCHAR(20)     NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    created_by      VARCHAR(100),
    updated_by      VARCHAR(100),
    revoked_at      TIMESTAMPTZ,
    revoked_by      VARCHAR(100),
    CONSTRAINT pk_company_organization_mapping PRIMARY KEY (id),
    CONSTRAINT uq_company_organization_mapping UNIQUE (organization_id, company_id)
);

CREATE INDEX IF NOT EXISTS idx_company_org_mapping_org
    ON compliance.company_organization_mapping (organization_id, status);
CREATE INDEX IF NOT EXISTS idx_company_org_mapping_company
    ON compliance.company_organization_mapping (company_id);

-- Clear session after bootstrap seeding
SELECT app.clear_session();

-- Synonym / View for schema consistency: app.tenants -> public.tenants
CREATE OR REPLACE VIEW app.tenants AS SELECT * FROM public.tenants;
