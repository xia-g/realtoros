# M5 Independent Review — Membership Architecture Finding

**Status: CONFIRMED — pre-existing identity-model gap. Classification: separate
architectural finding, NOT an M5 code defect. Blocks deployment against a clean
canonical database for any authenticated vertical slice (including M5).**

## Evidence chain

1. **Live API path**
   `backend/api/dependencies.py:165` `get_active_tenant_context` →
   `repo.list_active_by_user(user_uuid)` →
   `SQLAlchemyOrganizationMembershipRepository`
   (`backend/infrastructure/organization/repositories/membership_repository.py`)
   → model `OrganizationMember`
   (`backend/models/organization_member.py:34`) `__tablename__ = "organization_members"`,
   no explicit schema → **`public.organization_members`**.

2. **Canonical bootstrap**
   `backend/migrations/ddl/canonical_schema_bootstrap.sql` creates
   **`app.memberships`** (line 660) and **does not** create
   `public.organization_members` (grep: 0 matches). The legacy
   `public.organization_members` is only created by archived migration
   `legacy_archive/054_organization_members.py`.

3. **Concealment**
   - HTTP contract tests (`test_m5_document_upload_promote.py:598-634`) override
     `get_active_tenant_context` + `get_current_user_or_403` +
     `get_bound_document_session`, so membership resolution is never executed.
   - Service-level tests bind `ActorContext` directly (no membership lookup).

## Answers to the four required questions

1. **Does the live API depend on a legacy table absent from canonical bootstrap?**
   YES — `public.organization_members`, absent from
   `canonical_schema_bootstrap.sql`; present only via archived legacy migration
   054 and in the current dev DB.

2. **Can M5 deploy against a clean canonical DB without the legacy table?**
   NO — every authenticated `/api/v1/documents/*` request resolves membership
   first; without the table it errors before `DocumentService`. Live works only
   because the dev DB still carries the legacy table.

3. **Do dependency overrides hide the discrepancy in tests?**
   YES — the HTTP contract tests override the membership dependency; service
   tests bypass it. RLS is genuinely tested, but membership is not.

4. **Which task must resolve it, and does it block future slices?**
   A dedicated identity/governance task must align `get_active_tenant_context`
   to `app.memberships` (or consciously re-introduce the legacy table into the
   canonical bootstrap). M5 must not invent an identity model. It **blocks any
   vertical slice deployed against a clean canonical DB**, including M5 in a real
   deployment, until resolved.
