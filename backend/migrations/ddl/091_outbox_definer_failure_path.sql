-- 091_outbox_definer_failure_path.sql
--
-- CO-4 branch B, §3.1-3.3 of CO4_DDL_RLS_CHANGE_REQUEST_20261130.md, as amended
-- by the Owner decision of 2026-11-30 (dev cluster only; DDL/RLS freeze stays
-- ACTIVE for everything outside this file and §3.4 remains untouched):
--   * §3.1 provision the dedicated NOLOGIN BYPASSRLS role outbox_definer and
--     hand it claim_batch (the Owner confirmed BYPASSRLS is required here:
--     tenant_isolation_hard is RESTRICTIVE, so a NOBYPASSRLS definer claims
--     zero rows and the publisher silently no-ops);
--   * §3.2 add outbox.mark_failed (retry / backoff / DEAD_LETTER failure path),
--     body verified against the frozen canonical DDL: PENDING on retry, never
--     a NULL next_attempt_at, dead_letter_reason 'MAX_ATTEMPTS',
--     total_attempts NOT NULL;
--   * §3.3 replace outbox.mark_published with a 5-argument version that takes
--     the event tenant and rejects cross-tenant acknowledgements; the old
--     4-argument overload is dropped after the dependency check (no caller left).
--
-- Idempotent; safe to re-run as a role with CREATEROLE (postgres).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_definer') THEN
        CREATE ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS;
    ELSE
        ALTER ROLE outbox_definer NOLOGIN NOINHERIT BYPASSRLS;
    END IF;
END;
$$;

GRANT USAGE ON SCHEMA outbox TO outbox_definer;
GRANT SELECT, UPDATE ON outbox.outbox_events TO outbox_definer;
GRANT INSERT ON outbox.outbox_dead_letter TO outbox_definer;

ALTER FUNCTION outbox.claim_batch(int, int) OWNER TO outbox_definer;

-- §3.2 failure path. Statuses mirror the publisher: retry re-arms PENDING
-- (claim_batch never reclaims FAILED), DEAD_LETTER keeps next_attempt_at
-- (NOT NULL, no default) and archives with reason 'MAX_ATTEMPTS' per
-- ck_outbox_dead_letter_reason, carrying total_attempts (NOT NULL).
CREATE OR REPLACE FUNCTION outbox.mark_failed(
    p_event_id       uuid,
    p_occurred_at    timestamptz,
    p_tenant_id      uuid,
    p_status         text,
    p_error          text,
    p_attempts       int,
    p_next_attempt_at timestamptz DEFAULT NULL
) RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_rows int;
BEGIN
    IF p_tenant_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'mark_failed: tenant id is required';
    END IF;
    IF p_status NOT IN ('PENDING', 'FAILED', 'DEAD_LETTER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = format('mark_failed: unsupported status %s', p_status);
    END IF;

    UPDATE outbox.outbox_events o
       SET status           = p_status,
           attempts         = p_attempts,
           last_error       = p_error,
           next_attempt_at  = CASE WHEN p_status = 'PENDING'
                                   THEN COALESCE(p_next_attempt_at, clock_timestamp())
                                   ELSE o.next_attempt_at END,
           claimed_at       = NULL,
           claimed_by       = NULL,
           locked_until     = NULL
     WHERE o.event_id    = p_event_id
       AND o.occurred_at = p_occurred_at
       AND o.tenant_id   = p_tenant_id
       AND o.status      = 'PROCESSING';

    GET DIAGNOSTICS v_rows = ROW_COUNT;
    IF v_rows <> 1 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('mark_failed: event %s is not a PROCESSING event of tenant %s',
                             p_event_id, p_tenant_id);
    END IF;

    IF p_status = 'DEAD_LETTER' THEN
        INSERT INTO outbox.outbox_dead_letter (
            event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
            aggregate_seq, event_type, event_version, event_payload,
            total_attempts, dead_letter_reason, last_error, archived_at
        )
        SELECT event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
               aggregate_seq, event_type, event_version, event_payload,
               p_attempts, 'MAX_ATTEMPTS', p_error, clock_timestamp()
          FROM outbox.outbox_events
         WHERE event_id = p_event_id
           AND occurred_at = p_occurred_at
           AND tenant_id = p_tenant_id;
    END IF;

    RETURN v_rows;
END;
$$;

-- §3.3 tenant-aware acknowledgement. The 4-argument overload is dropped
-- (dependency checked: no caller remains); calls without the tenant now fail.
CREATE OR REPLACE FUNCTION outbox.mark_published(
    p_event_id    uuid,
    p_occurred_at timestamptz,
    p_outcome     text,
    p_error       text DEFAULT NULL,
    p_tenant_id   uuid DEFAULT NULL
) RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_outcome NOT IN ('PUBLISHED', 'FAILED', 'DEAD_LETTER') THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'mark_published: outcome must be PUBLISHED, FAILED or DEAD_LETTER';
    END IF;
    IF p_tenant_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = 'mark_published: tenant id is required';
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
       AND o.occurred_at = p_occurred_at
       AND o.tenant_id   = p_tenant_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002',
            MESSAGE = format('mark_published: event %s not visible to tenant %s',
                             p_event_id, p_tenant_id);
    END IF;
END;
$$;

DROP FUNCTION IF EXISTS outbox.mark_published(uuid, timestamptz, text, text);

ALTER FUNCTION outbox.mark_published(uuid, timestamptz, text, text, uuid)
    OWNER TO outbox_definer;
ALTER FUNCTION outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz)
    OWNER TO outbox_definer;

GRANT EXECUTE ON FUNCTION outbox.claim_batch(int, int) TO realtoros;
GRANT EXECUTE ON FUNCTION outbox.mark_published(uuid, timestamptz, text, text, uuid) TO realtoros;
GRANT EXECUTE ON FUNCTION outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz) TO realtoros;
