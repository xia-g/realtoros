-- 116_audit_access_log.sql — full user-access log (who did what, through which channel).
--
-- Scope: new partitioned table audit.access_log, its partitions and indexes, plus
-- one retention setting row. No change to existing tables, no data backfill.
--
-- Why a second table next to audit.audit_records: audit_records is the entity-change
-- trail (INSERT/UPDATE/DELETE with old/new values). Access logging is wider — every
-- API request and every panel navigation, including reads and anonymised attempts —
-- and is high volume, so it lives apart with its own indexes and retention.
--
-- Party model:
--   channel   — how the actor came in: web panel, API, MCP, telegram, email, worker
--   event_type— what happened: api.request, ui.navigation, ui.action, auth.login, ...
--   actor     — the authenticated user when there is one, otherwise ANONYMOUS
--
-- Retention: audit.access_log is append-only for the runtime (SELECT/INSERT only is
-- granted by init_runtime_privileges; UPDATE/DELETE are not). Old rows are removed by
-- the admin-side function audit.fn_purge_access_log(), driven by
-- retention.access_log_days, or by dropping whole partitions.

BEGIN;

CREATE TABLE IF NOT EXISTS audit.access_log (
    access_id        UUID        NOT NULL DEFAULT gen_random_uuid(),
    occurred_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    tenant_id        UUID        NULL,
    actor_user_id    UUID        NULL,
    actor_type       VARCHAR(16) NOT NULL DEFAULT 'USER',
    actor_ref        VARCHAR(128) NULL,
    channel          VARCHAR(16) NOT NULL,
    event_type       VARCHAR(64) NOT NULL,
    http_method      VARCHAR(10) NULL,
    path             TEXT        NULL,
    http_status      SMALLINT    NULL,
    duration_ms      INTEGER     NULL,
    request_id       VARCHAR(64) NULL,
    correlation_id   VARCHAR(64) NULL,
    ip_address       INET        NULL,
    user_agent       TEXT        NULL,
    entity_type      VARCHAR(64) NULL,
    entity_id        UUID        NULL,
    outcome          VARCHAR(16) NOT NULL DEFAULT 'ok',
    detail           JSONB       NULL,

    CONSTRAINT pk_access_log PRIMARY KEY (occurred_at, access_id),

    CONSTRAINT ck_access_log_actor_type
        CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER', 'ANONYMOUS')),

    CONSTRAINT ck_access_log_actor_attribution
        CHECK ( (actor_type = 'USER' AND actor_user_id IS NOT NULL)
             OR (actor_type = 'ANONYMOUS' AND actor_user_id IS NULL)
             OR (actor_type IN ('SERVICE', 'WORKER')
                    AND actor_user_id IS NULL AND actor_ref IS NOT NULL) ),

    CONSTRAINT ck_access_log_channel
        CHECK (channel IN ('web', 'api', 'mcp', 'telegram', 'email', 'worker', 'system')),

    CONSTRAINT ck_access_log_event_type
        CHECK (length(event_type) > 0),

    CONSTRAINT ck_access_log_outcome
        CHECK (outcome IN ('ok', 'denied', 'error')),

    CONSTRAINT ck_access_log_http_status
        CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),

    CONSTRAINT ck_access_log_duration
        CHECK (duration_ms IS NULL OR duration_ms >= 0),

    CONSTRAINT ck_access_log_detail_size
        CHECK (detail IS NULL OR length(detail::text) <= 16384)
) PARTITION BY RANGE (occurred_at);

-- Quarterly partitions plus a DEFAULT net, so an access write never fails for lack
-- of a partition. Operational rule: before attaching a new range, move the rows that
-- belong to it out of DEFAULT (same rule as audit.audit_records).
CREATE TABLE IF NOT EXISTS audit.access_log_y2026q4 PARTITION OF audit.access_log
    FOR VALUES FROM ('2026-10-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.access_log_y2027q1 PARTITION OF audit.access_log
    FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');

CREATE TABLE IF NOT EXISTS audit.access_log_default PARTITION OF audit.access_log DEFAULT;

-- Query paths: one tenant's trail, one user's trail, one screen/action, one entity.
CREATE INDEX IF NOT EXISTS idx_access_log_tenant_time
    ON audit.access_log (tenant_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_access_log_user_time
    ON audit.access_log (actor_user_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_access_log_channel_event_time
    ON audit.access_log (channel, event_type, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_access_log_entity
    ON audit.access_log (entity_type, entity_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_access_log_path
    ON audit.access_log (path, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_access_log_occurred_at_brin
    ON audit.access_log USING brin (occurred_at);

-- Retention setting for existing databases; 093 carries the same row for fresh ones.
INSERT INTO public.system_settings (setting_key, setting_value, description)
VALUES (
    'retention.access_log_days',
    '365'::jsonb,
    'Days an access-log record (API call, panel navigation, channel event) is kept'
)
ON CONFLICT (setting_key) DO NOTHING;

-- Admin-side purge: the runtime has no DELETE on audit, so this runs with the
-- installer's rights from an admin DSN. Pass p_days to override the setting.
CREATE OR REPLACE FUNCTION audit.fn_purge_access_log(p_days integer DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql
AS $$
DECLARE
    v_days integer := p_days;
    v_deleted bigint;
BEGIN
    IF v_days IS NULL THEN
        SELECT COALESCE((setting_value)::text::integer, 365)
          INTO v_days
          FROM public.system_settings
         WHERE setting_key = 'retention.access_log_days';
        v_days := COALESCE(v_days, 365);
    END IF;
    IF v_days < 1 THEN
        RAISE EXCEPTION 'retention window must be at least one day, got %', v_days;
    END IF;
    DELETE FROM audit.access_log
     WHERE occurred_at < now() - make_interval(days => v_days);
    GET DIAGNOSTICS v_deleted = ROW_COUNT;
    RETURN v_deleted;
END;
$$;

COMMIT;
