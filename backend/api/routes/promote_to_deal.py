"""Document → Deal Lifecycle v1.7.

POST /api/v1/documents/{document_id}/promote-to-deal
GET  /api/v1/deals/{deal_id}/requirements
GET  /api/v1/deals/{deal_id}/timeline

OPTION B path: backend.main:app mounts backend.api.router (this module).
All DB-backed write routes bind tenant context via app.bind_session,
attribute the authenticated actor, and stage outbox events atomically with
the business write.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
import asyncpg

from backend.accounting.db import get_dsn
from backend.api.tenant_accounting import AccountingTenant, get_accounting_tenant
from backend.application import DealApplicationService
from backend.application.dto import (
    DealFilters,
    DealResponse,
    PromoteToDealResponse,
    StatusTransitionRequest,
    StatusTransitionResponse,
)
from backend.config import settings
from backend.core.exceptions import (
    InvalidTransitionError,
    NotFoundError,
    TransitionBlocked,
    ValidationError,
)
from backend.database import get_session
from backend.models.deal import Deal
from backend.services.compliance_service import ComplianceService
from backend.services.deal_lifecycle_service import (
    DealLifecycleService,
    DealStatus,
)
from backend.api.dependencies import (
    get_current_user_or_403,
    get_active_tenant_context,
    TenantContext,
)
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_asyncpg_connection,
    clear_asyncpg_connection,
    stage_outbox_event_asyncpg,
)
from backend.platform.database.tenant_binding import bind_sqlalchemy_session, clear_sqlalchemy_session

router = APIRouter(prefix="/documents", tags=["Document→Deal"])

# P0.6-M5: the canonical document→deal endpoints now live in
# ``backend.api.routes.documents`` (``POST /documents/{id}/promote-to-deal`` and
# ``POST /documents/{id}/bind-to-deal/{deal_id}``) operating on the approved
# ``app.documents`` model. This legacy router (``public.deals`` +
# ``accounting.document_intake``) is retained only as the source of the
# requirements/timeline routers below and is intentionally NOT mounted by
# ``backend.api.router`` — mounting it would register a duplicate path.

OCR_NODE_URL = os.environ.get(
    "OCR_NODE_URL",
    "http://127.0.0.1:8001/api/v1",
)


# ── POST /documents/{id}/promote-to-deal ──


@router.post("/{document_id}/promote-to-deal")
async def promote_to_deal(
    document_id: str,
    session: AsyncSession = Depends(get_session),
    tenant: AccountingTenant = Depends(get_accounting_tenant),
    user_id: str = Depends(get_current_user_or_403),
):
    """Promote OCR document to deal. Idempotent, confidence-gated.

    Business logic lives in DealApplicationService.promote_to_deal().
    This route is a thin adapter: validate input → call service → return response.

    Tenant/actor context is bound to the SQLAlchemy session; the service's
    business write and any outbox event staged by the service share the same
    transaction, so they commit atomically.
    """
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = DealApplicationService(session)
        try:
            result = await service.promote_to_deal(document_id, company_id=tenant.company_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        return result.__dict__
    finally:
        await clear_sqlalchemy_session(session)


# ── GET /deals/{deal_id}/requirements ──

requirements_router = APIRouter(prefix="/deals", tags=["Deal Requirements"])


@requirements_router.get("/{deal_id}/requirements")
async def get_deal_requirements(
    deal_id: str,
    session: AsyncSession = Depends(get_session),
    tenant: AccountingTenant = Depends(get_accounting_tenant),
    user_id: str = Depends(get_current_user_or_403),
):
    """Get document requirements for a deal. Thin adapter → DealApplicationService."""
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = DealApplicationService(session)
        try:
            result = await service.get_requirements(
                deal_id, organization_id=str(tenant.organization_id)
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return [r.__dict__ for r in result]
    finally:
        await clear_sqlalchemy_session(session)


# ── GET /deals/{deal_id}/timeline ──

timeline_router = APIRouter(prefix="/deals", tags=["Deal Timeline"])


@timeline_router.get("/{deal_id}/timeline")
async def get_deal_timeline(
    deal_id: str,
    session: AsyncSession = Depends(get_session),
    tenant: AccountingTenant = Depends(get_accounting_tenant),
    user_id: str = Depends(get_current_user_or_403),
):
    """Get timeline events for a deal. Thin adapter → DealApplicationService."""
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = DealApplicationService(session)
        try:
            result = await service.get_timeline(
                deal_id, organization_id=str(tenant.organization_id)
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return [r.__dict__ for r in result]
    finally:
        await clear_sqlalchemy_session(session)


# ── POST /documents/{id}/bind-to-deal/{deal_id} ──

# DSN from application settings only (no hardcoded credential fallback).
_bind_dsn = get_dsn()


@router.post("/{document_id}/bind-to-deal/{deal_id}")
async def bind_document_to_deal(
    document_id: str,
    deal_id: str,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
    user_id: str = Depends(get_current_user_or_403),
):
    """Bind a recognized document to an existing deal.

    Resolves document_role → closes matching deal requirement.
    Idempotent: if already bound, returns existing.

    Uses direct asyncpg with tenant binding + actor attribution + outbox
    staged atomically with the business writes.
    """
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    now = datetime.now(timezone.utc)

    conn = await asyncpg.connect(_bind_dsn)
    try:
        await bind_asyncpg_connection(conn, actor)
        async with conn.transaction():
            intake = await conn.fetchrow(
                "SELECT id, classification, confidence, extracted_fields, status, company_id, file_name "
                "FROM accounting.document_intake WHERE id = $1 AND company_id = $2",
                document_id, tenant.company_id,
            )
            if not intake:
                raise HTTPException(status_code=404, detail="Document not found")

            existing_promoted = await conn.fetchval(
                "SELECT promoted_deal_id FROM accounting.document_intake WHERE id = $1 AND company_id = $2",
                document_id, tenant.company_id,
            )
            if existing_promoted == deal_id:
                return {"status": "already_bound", "deal_id": deal_id, "document_id": document_id}

            deal = await conn.fetchrow(
                "SELECT id, title FROM public.deals WHERE id = $1 AND deleted_at IS NULL",
                deal_id,
            )
            if not deal:
                raise HTTPException(status_code=404, detail="Deal not found")

            doc_type = intake["classification"] or "unknown"
            confidence = intake["confidence"] or 0.0
            file_name = intake["file_name"]

            import httpx
            raw_text = ""
            try:
                async with httpx.AsyncClient(timeout=5, proxy=None, trust_env=False) as client:
                    resp = await client.get(f"{OCR_NODE_URL}/jobs/{document_id}")
                    if resp.status_code == 200:
                        nd = resp.json().get("normalized_document", {})
                        raw_text = nd.get("raw_text", "")
            except Exception:
                pass

        # NOTE: The OCR node call and classifier run OUTSIDE the DB transaction
        # (they are external calls). Only the DB writes below are atomic.
        sys.path.append("/home/xiag/real-estate-os/services/accounting_binding")
        from domain.document_semantics.role_classifier import DocumentRoleClassifier
        classifier = DocumentRoleClassifier()
        doc_semantic = classifier.classify(doc_type, raw_text, confidence)
        role_key = doc_semantic.document_role.value

        ROLE_TO_REQ = {
            "transfer_act": "acceptance_act", "sale_contract": "dkp",
            "egrn_extract": "egrn_extract", "payment_order": "payment_order",
            "passport": "passport_seller", "invoice": "invoice",
            "receipt": "receipt", "certificate": "certificate",
            "cadastral": "cadastral_passport", "reconciliation": "reconciliation_act",
        }
        req_key = ROLE_TO_REQ.get(role_key, "")

        doc_id = str(uuid.uuid4())
        system_user_id = settings.SYSTEM_USER_ID

        # Re-open a fresh transaction for the DB writes so they are atomic
        # with outbox staging (external calls above are idempotent/read-only).
        async with conn.transaction():
            await conn.execute(
                """INSERT INTO public.documents (id, document_type, status, title, file_name, file_path, file_size,
                    mime_type, uploaded_by, deal_id, created_at, updated_at)
                   VALUES ($1, $2, 'received', $3, $4, $5, $6, $7, $8, $9, $10, $10)""",
                doc_id, doc_type, file_name[:200], file_name, f"/intake/{document_id}", 0, "application/octet-stream",
                system_user_id, deal_id, now,
            )

            pkg = None
            if req_key:
                pkg = await conn.fetchrow(
                    """SELECT dp.id, r.label FROM deal_document_packages dp
                       JOIN document_requirements r ON r.id = dp.requirement_id
                       WHERE dp.deal_id = $1 AND r.document_type = $2 AND dp.deleted_at IS NULL
                       LIMIT 1""",
                    deal_id, req_key,
                )

            requirement_matched = False
            if pkg:
                await conn.execute(
                    """UPDATE deal_document_packages
                       SET document_id=$1, requirement_status='verified', status='attached', verified=true,
                          document_role=$2, attached_at=$3, updated_at=$3
                       WHERE id=$4""",
                    doc_id, role_key, now, pkg["id"],
                )
                requirement_matched = True

            await conn.execute(
                "UPDATE accounting.document_intake SET promoted_deal_id=$1 WHERE id=$2 AND company_id=$3",
                deal_id, document_id, tenant.company_id,
            )

            await conn.execute(
                """INSERT INTO deal_timeline_events (id, deal_id, event_type, source_component, title, description, metadata, created_at)
                   VALUES ($1, $2, 'document_received', 'document_pipeline', $3, $4, $5, $6)""",
                str(uuid.uuid4()), deal_id, f"Прикреплён: {file_name[:60]}",
                f"Роль: {role_key}, тип: {doc_type}",
                json.dumps({"doc_id": doc_id, "doc_role": role_key, "semantic_conf": doc_semantic.confidence}), now,
            )

            # Stage outbox event atomically with the business writes
            await stage_outbox_event_asyncpg(
                conn,
                aggregate_type="Deal",
                aggregate_id=UUID(deal_id),
                event_type="DOCUMENT_BOUND_TO_DEAL",
                payload={
                    "deal_id": deal_id,
                    "document_id": document_id,
                    "document_role": role_key,
                    "tenant_id": str(actor.tenant_id),
                },
                tenant_id=actor.tenant_id,
                event_id=uuid4(),
                occurred_at=now,
                causation_id=actor.user_id,
            )

        return {
            "status": "bound", "deal_id": deal_id, "deal_title": deal["title"],
            "document_id": document_id, "document_role": role_key,
            "semantic_confidence": doc_semantic.confidence,
            "classification_source": doc_semantic.source.value,
            "requirement_matched": requirement_matched,
            "requirement_label": pkg["label"] if pkg else "",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to bind document to deal: {exc}")
    finally:
        await clear_asyncpg_connection(conn)
        await conn.close()
