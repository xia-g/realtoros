-- 118_agent_api_keys.sql — long-lived keys that agents and integrations use.
--
-- Until now the only way into the API was a user's JWT: an agent (MCP client, a
-- script, an n8n flow) had to log in as a human. This table holds non-human
-- credentials instead: a hashed secret, a display prefix, scopes and a revocation
-- timestamp. The plaintext is shown once, at creation; only the hash is stored.

BEGIN;

CREATE TABLE IF NOT EXISTS public.agent_api_keys (
    key_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES public.tenants (tenant_id) ON DELETE CASCADE,
    label        text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
    token_prefix text NOT NULL,
    token_hash   text NOT NULL UNIQUE,
    scopes       text[] NOT NULL DEFAULT '{}'::text[],
    is_active    boolean NOT NULL DEFAULT true,
    created_at   timestamptz NOT NULL DEFAULT now(),
    created_by   uuid,
    last_used_at timestamptz,
    revoked_at   timestamptz
);

CREATE INDEX IF NOT EXISTS idx_agent_api_keys_tenant
    ON public.agent_api_keys (tenant_id, created_at DESC);

COMMENT ON TABLE public.agent_api_keys IS
    'Non-human API credentials (agents, MCP clients, integrations); only the sha256 of the token is stored';

COMMIT;
