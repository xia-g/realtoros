-- 094_outbox_claim_batch_skip_inactive_tenants.sql
--
-- P0-C2, Owner decision W-2 (2026-12-02): a tenant that is not ACTIVE must not
-- continue business processing. The publisher must therefore stop claiming its
-- events — but without losing them and without burning retries.
--
-- WHAT CHANGES
--   * outbox.claim_batch() gains a tenant-usability predicate INSIDE the WHERE
--     clause, so the filter runs BEFORE "ORDER BY occurred_at LIMIT
--     p_batch_size": a backlog owned by a suspended tenant can no longer
--     occupy the batch window and starve active tenants.
--   * Skipped rows are untouched: status stays PENDING (or PROCESSING with an
--     expired lease), claimed_at/locked_until are not written, attempts is not
--     incremented, next_attempt_at is not moved. Nothing is deleted. When the
--     tenant returns to ACTIVE the same rows become claimable again and normal
--     idempotency rules apply — no retry loop, no lost event.
--   * New read-only helper outbox.inactive_tenant_backlog() so the publisher can
--     log WHICH tenants are being skipped and why (W-2: log tenant id and
--     reason). It exposes tenant ids and backlog sizes only, no business data.
--
-- PRIVILEGES
--   claim_batch and the helper are SECURITY DEFINER owned by outbox_definer
--   (NOLOGIN NOINHERIT BYPASSRLS). outbox_definer gets a column-level SELECT on
--   public.tenants (tenant_id, status) and nothing else; the request-path role
--   gains EXECUTE on the helper and no table privilege anywhere.
--
-- STATUS: prepared for approval. NOT APPLIED. Apply with
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f backend/migrations/ddl/094_outbox_claim_batch_skip_inactive_tenants.sql
--
-- Idempotent: guarded CREATE OR REPLACE / GRANT / OWNER statements.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_definer') THEN
        RAISE EXCEPTION 'outbox_definer is missing: apply 090/091 first';
    END IF;
END;
$$;

-- The definer reads tenant status; column-level so the blast radius stays small.
GRANT SELECT (tenant_id, status) ON public.tenants TO outbox_definer;

CREATE OR REPLACE FUNCTION outbox.claim_batch(p_batch_size integer DEFAULT 100, p_lease_seconds integer DEFAULT 60)
 RETURNS TABLE(event_id uuid, occurred_at timestamp with time zone, tenant_id uuid, aggregate_type character varying, aggregate_id uuid, aggregate_seq bigint, event_type character varying, event_version character varying, event_payload jsonb, attempts integer)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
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
        WHERE (
                  (e.status = 'PENDING' AND e.next_attempt_at <= clock_timestamp())
               OR (e.status = 'PROCESSING' AND e.locked_until < clock_timestamp())
              )
          -- P0-C2 / W-2: only an ACTIVE tenant may be processed. Evaluated
          -- before ORDER BY ... LIMIT, so an inactive tenant's backlog cannot
          -- fill the batch. Rows that fail this predicate are not updated at
          -- all: they keep their status, lease and attempts.
          AND EXISTS (
                  SELECT 1
                  FROM public.tenants t
                  WHERE t.tenant_id = e.tenant_id
                    AND t.status = 'ACTIVE'
              )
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
$function$;

ALTER FUNCTION outbox.claim_batch(integer, integer) OWNER TO outbox_definer;

-- Observability for W-2: which tenants are skipped, and how much is waiting.
-- Read-only; returns no payload, no aggregate identity.
CREATE OR REPLACE FUNCTION outbox.inactive_tenant_backlog(p_limit integer DEFAULT 50)
 RETURNS TABLE(tenant_id uuid, tenant_status character varying, pending_count bigint, oldest_occurred_at timestamp with time zone)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 500 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'inactive_tenant_backlog: p_limit must be between 1 and 500';
    END IF;

    RETURN QUERY
    SELECT e.tenant_id,
           t.status,
           count(*)::bigint,
           min(e.occurred_at)
    FROM outbox.outbox_events e
    JOIN public.tenants t ON t.tenant_id = e.tenant_id
    WHERE e.status IN ('PENDING', 'PROCESSING')
      AND t.status <> 'ACTIVE'
    GROUP BY e.tenant_id, t.status
    ORDER BY min(e.occurred_at)
    LIMIT p_limit;
END;
$function$;

ALTER FUNCTION outbox.inactive_tenant_backlog(integer) OWNER TO outbox_definer;

REVOKE ALL ON FUNCTION outbox.inactive_tenant_backlog(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION outbox.inactive_tenant_backlog(integer) TO outbox_definer;
-- The publisher calls the helper from the request path, i.e. as the
-- NOBYPASSRLS runtime role (realtoros_rls), so revoking PUBLIC alone would turn the
-- W-2 audit trail into a silent permission error. The grant is EXECUTE on a
-- read-only function that returns tenant ids and counts only: no table
-- privilege and no business data.
GRANT EXECUTE ON FUNCTION outbox.inactive_tenant_backlog(integer) TO realtoros_rls;
