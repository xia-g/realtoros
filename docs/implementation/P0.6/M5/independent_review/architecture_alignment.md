# M5 Independent Review — Architecture Alignment Findings

**Verdict for this area: PASS**

## Canonical persistence model
- M5 service (`backend/application/document_service.py`) issues SQL only against
  `app.documents`, `app.document_versions` (metadata + version), plus
  `app.deals`/`app.properties`/`app.clients` (association validation).
- No `public.documents`, `public.document_intake`, `accounting.document_intake`,
  or `deal_document_packages` in the service or the mounted route module.

## Routing
- `backend/api/router.py:50` mounts `documents_router` at prefix `/documents`.
- `backend/api/router.py:26` imports only `requirements_router, timeline_router`
  from `backend.api.routes.promote_to_deal`.
- The legacy promote `router` object in `promote_to_deal.py:63` is defined but
  **not imported/mounted**. Exactly one active `promote-to-deal` route exists
  (`documents.py:298-327`). No duplicate mounted path.

## ADR / canonical DDL
- No ADR modified by M5.
- Canonical DDL `app.documents`/`app.document_versions` (bootstrap lines 952-989)
  unchanged by M5.

## Boundaries
- Service → storage via composition root only
  (`build_local_write_adapter` / `build_storage_adapter`); no inline S3/FS code
  in the service. Repository-equivalent is raw parameterized SQL (consistent
  with the canonical vertical-slice pattern used in M4).

## Non-blocking observations
- Dead unmounted legacy handler in `promote_to_deal.py` still references
  `accounting.document_intake`; harmless (not mounted) but should be retired.
