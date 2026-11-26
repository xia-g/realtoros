# P0.6-F — API-to-PostgreSQL Persistence Integration

**Task ID:** `p0-6-f-api-postgres-integration`
**Repository:** `/home/xiag/real-estate-os`
**Branch:** `master`
**Git HEAD (before and after):** `faabf30fe6fead08088f83ba971ba4d154b3e109`
**Date:** 2026-11-23

---

## 1. Root cause of the in-memory API persistence gap

`backend/app/router.py` instantiated module-level singletons:

```python
_client_repo = InMemoryRepository[Client]()
_deal_repo   = InMemoryRepository[Deal]()
_ledger_repo = InMemoryRepository[LedgerEntry]()
_uow         = InMemoryUnitOfWork()
```

The P0.6-E persistence layer (`PostgresRepository`, `PostgresUnitOfWork`) was
implemented, tested against the real database, and accepted — but the running
application never referenced it. Every API write went to a Python dict, was
discarded at process exit, and never reached PostgreSQL, never passed through
RLS, and never staged an outbox event.

Three secondary defects surfaced once the wiring was actually exercised:

| # | Defect | Impact |
|---|--------|--------|
| D-1 | `PostgresRepository._map_aggregate_to_columns` only copied attributes whose *name* equalled a column name | `Deal.agreed_price` never reached `transaction_price`; `Client.full_name` never reached `first_name`/`last_name`; writes persisted `0` / `DEFAULT` |
| D-2 | `Decimal` values were outside the accepted type tuple | Persisted numeric fields silently degraded to the NOT NULL default |
| D-3 | Engine used a connection pool (`pool_size`/`max_overflow`) | Pooled asyncpg connections bound to one event loop raised `attached to a different loop` under per-test loops |

D-1 and D-2 meant the API *appeared* to work (the response echoed the request
body) while the database held garbage. The earlier green tests asserted only the
echoed response, never the persisted row — which is why the gap survived.

---

## 2. Files changed

| File | Change |
|------|--------|
| `backend/app/router.py` | In-memory singletons replaced with per-request `PostgresUnitOfWork` + `create_repository`; tenant binding, actor attribution |
| `backend/database.py` | Engine switched to `NullPool` |
| `backend/platform/database/postgres_repository.py` | Field-alias layer (`_FIELD_ALIASES`, `_expand_aliases`), composed-column read mapping, `Decimal` support, `actor_id`, `_ensure_columns_meta()` on read paths |
| `tests/integration/app/test_api_postgres_persistence.py` | API→PostgreSQL persistence tests + outbox leak guard |
| `tests/integration/app/test_api_security_and_transactions.py` | **New** — 7 security/transaction verification tests |
| `tests/target/test_api_routes.py` | Rewritten against real PostgreSQL with FK seeding |

---

## 3. Session / Unit-of-Work lifecycle

One session and one transaction per request:

```python
uow = PostgresUnitOfWork(tenant_id=ctx.tenant_id, user_id=ctx.user_id)
async with uow:                                   # __aenter__: bind_session
    repo = create_repository(uow.session, Client, actor_id=ctx.user_id)
    service = ClientApplicationService(repo, uow)
    client = await service.create_lead(ctx, ...)  # service commits via uow
# __aexit__: clear_session + close
```

- `PostgresUnitOfWork.__aenter__` issues `app.bind_session(tenant, user, actor_type, service)`.
- `commit()` flushes staged domain events into `outbox.outbox_events` **in the same transaction** as the aggregate.
- `__aexit__` rolls back on any exception, then always runs `app.clear_session()` and closes the session.

No second engine or session factory was introduced — `PostgresUnitOfWork`
defaults to `backend.database.async_session_factory`.

---

## 4. Tenant context and connection cleanup

`bind_session` sets transaction-scoped GUCs consumed by RLS policies.
`clear_session` resets `app.current_tenant_id`, `app.current_user_id`,
`app.current_actor_type`, `app.current_service_id`.

Verified by `test_tenant_context_cleared_after_uow`: after the UoW exits,
`app.current_tenant_id()` is `NULL` on a fresh session.

`NullPool` guarantees no asyncpg connection outlives its checkout, so a
connection cannot carry one tenant's GUCs into another request, and no
connection is reused across asyncio event loops.

---

## 5. Repository integration

`create_repository(session, Aggregate, actor_id=...)` resolves
`(schema, table, pk)` from `AGGREGATE_TABLE_REGISTRY` and introspects
`information_schema.columns` (cached in `_TABLE_COLUMNS_CACHE`).

Write path now applies a field-alias layer:

| Domain field | Database column(s) |
|---|---|
| `agreed_price` | `transaction_price` |
| `status` | `qualification_status` (upper-cased; DB enum is upper, API vocabulary lower) |
| `full_name` | `first_name` + `last_name` (split on first space) |

Read path reverses the same mapping (`get_by_id` / `list_by_tenant`), so the
API contract (`full_name`, `status`, `agreed_price`, lowercase) is preserved.

`_ensure_columns_meta()` is now called on read paths too, so column metadata is
available before the first write.

---

## 6. Actor attribution

`actor_id=ctx.user_id` flows into `PostgresRepository`, populating
`created_by` / `updated_by` / `posted_by` (and `deals.lead_agent_id`, the
mandatory agent FK) from the authenticated token subject — never from a random
UUID or the tenant id.

Verified by `test_actor_attribution_is_persisted`: `created_by` equals the JWT
`sub` and `created_at` is set.

---

## 7. Deal FK fixture correction

`app.deals` requires `property_id` (FK → `app.properties`) and `lead_agent_id`
(FK → `public.users`), both NOT NULL. `app.properties` in turn requires
`property_type`, `address_raw`, `address_parsed`, `total_area` and carries a
**globally unique** partial index `uq_properties_cadastral` on
`cadastral_number`.

Fixtures now seed tenant → user → property with a UUID-derived unique cadastral
number (`77:01:{prop_id.int % 10**7:07d}:1`), bind the tenant session before the
tenant-scoped insert (RLS requires it), and never disable or weaken a
constraint.

---

## 8. Transaction rollback and isolation evidence

| Property | Test | Result |
|---|---|---|
| API write creates a real row | `test_api_write_then_read_roundtrip` | PASS |
| API read returns persisted data | `test_api_write_then_read_roundtrip` | PASS |
| Tenant A cannot read/modify Tenant B records | `test_tenant_a_cannot_read_tenant_b_records` | PASS |
| Unbound session cannot access tenant data | `test_unbound_session_cannot_read_tenant_scoped_rows` | PASS |
| Failed operation rolls back | `test_failed_operation_rolls_back` | PASS |
| Actor attribution populated | `test_actor_attribution_is_persisted` | PASS |
| Tenant context cleared between requests | `test_tenant_context_cleared_after_uow` | PASS |
| Outbox atomic with business transaction | `test_outbox_event_committed_atomically_with_aggregate` | PASS |

The roundtrip test reads back `first_name`/`last_name`/`qualification_status`
directly from `app.clients` — this is what exposed D-1/D-2 (persisted `DEFAULT`
instead of the submitted name).

---

## 9. Exact test results

```
tests/integration/app/          11 passed
tests/integration/database/     47 passed
tests/target/                   32 passed
------------------------------------------------
combined                        90 passed, 0 failed, 0 skipped
```

Suites are disjoint (no overlapping test files), so 90 is the unique test count.

Command:

```bash
PYTHONPATH=/home/xiag/real-estate-os/backend \
  python3 -m pytest tests/integration/app/ tests/integration/database/ tests/target/ -q
```

### Outbox cross-suite isolation

The outbox publisher suite calls `claim_batch(batch_size=100)`, which claims
**any** PENDING row regardless of which test created it. API tests that commit
an aggregate also stage an outbox event, so those events leaked into the
publisher suite and broke two of its assertions. Each API test module now
carries an `autouse` fixture that deletes its outbox rows after each test
(`set_config('app.worker_mode','true')` to satisfy the deletion policy). With
that guard the combined suite is green.

---

## 10. Known limitations

1. `_FIELD_ALIASES` is a flat global table, not per-aggregate. It is correct for
   the current `Deal`, `Client` and `LedgerEntry` mappings but a future aggregate
   that reuses `status` with a different column/enum would need scoping.
2. `full_name` splitting is naive (first space), so single-token names persist as
   `first_name='NAME', last_name='UNKNOWN'`. Acceptable for the development
   dataset; a real name model is a separate work item.
3. The repository still auto-fills remaining NOT NULL columns with synthetic
   defaults (random UUID for unmatched `*_id`). This keeps writes unblocked but
   can mask a genuinely missing domain FK — it should be narrowed as each
   aggregate gets an explicit mapping.
4. `tests/validation/smoke/test_api_smoke.py` requires a live server on
   `localhost:8000` with legacy accounting routes; it fails for environmental
   reasons unrelated to this task (every endpoint 404s with no server running).
5. `tests/accounting/reliability/` cannot be collected in the service venv
   because `prometheus_client` is absent — pre-existing, out of scope.

---

## 11. Git state

| | Value |
|---|---|
| HEAD before | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| HEAD after | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Commits / pushes / resets / checkouts / rebases | none |

Modified: `backend/database.py`
Untracked (new, clean target-state): `backend/app/router.py`,
`backend/platform/database/postgres_repository.py`,
`tests/integration/app/`, `tests/target/test_api_routes.py`

---

## 12. Acceptance status

| Requirement | Status |
|---|---|
| All relevant API routes use real PostgreSQL persistence | DONE |
| Shared session factory, one session/transaction per request | DONE |
| Tenant context bound via `app.bind_session` | DONE |
| Context cleared and connection released on success and exception | DONE |
| Actor attribution from `ctx.user_id` | DONE |
| PostgreSQL repositories used for API reads and writes | DONE |
| In-memory stubs removed from production API paths | DONE |
| Existing API contracts preserved | DONE |
| Deal FK test fixed without weakening constraints | DONE |
| Transaction/security/isolation verified | DONE (8/8) |
| Test results reported exactly | 90 passed, 0 failed, 0 skipped |
| Project Memory synchronized via native MCP tools | see follow-up |
