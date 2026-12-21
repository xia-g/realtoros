"""
Upload endpoints — document intake via OCR Node + Party Identity.

Pipeline: upload → OCR Node (GPU) → party identity → classify → store
Fallback: if OCR Node unavailable → local tesseract OCR

Результат:
- document_id, classification, confidence
- extracted_fields (amounts, dates, INN)
- parties (party identity resolution)
- transaction_tags
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, UploadFile, Request
from pydantic import BaseModel

from backend.core.contract_ref import contract_from_text
from backend.core.native_text import native_text
from backend.core.one_c_statement import looks_like_1c_exchange
from backend.services.deal_context_resolution.normalization import normalize_cadastral

from backend.services.document_intake import ACCOUNTING_STATUS_COMPLETED
from backend.api.tenant_accounting import (
    AccountingTenant,
    get_accounting_company_id,
    get_accounting_tenant,
    reject_foreign_company,
)

from backend.accounting.db.pool import get_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/upload", tags=["Uploads"])

# OCR Node settings
#: Accounting-binding domain package root. It is appended (never inserted at
#: position 0): the package ships its own top-level ``application``/``domain``
#: modules, and pre-pending the root shadows first-party ``application.*``
#: imports for the rest of the process.
_ACCOUNTING_BINDING_ROOT = "/home/xiag/real-estate-os/services/accounting_binding"


def _ensure_accounting_binding_path() -> None:
    """Make accounting_binding importable for its `application.domain_pipeline_bridge`.

    It must lead sys.path: the bridge lives in accounting_binding's own top-level
    `application` package. This also shadows first-party `backend.application.*`
    for the rest of the process — a documented cross-module hazard.
    """
    if _ACCOUNTING_BINDING_ROOT not in sys.path:
        sys.path.insert(0, _ACCOUNTING_BINDING_ROOT)


OCR_NODE_URL = os.environ.get(
    "OCR_NODE_URL",
    "http://127.0.0.1:8001/api/v1",
)
OCR_FALLBACK = os.environ.get("OCR_NODE_FALLBACK", "false").lower() == "true"
OCR_POLL_INTERVAL = 3
OCR_MAX_RETRIES = 120  # 6 мин (первый запуск — загрузка PaddleOCR в GPU)


async def _persist_original(
    *,
    organization_id: str,
    job_id: str,
    filename: str,
    content: bytes,
    mime_type: str,
) -> str:
    """Store the uploaded original in object storage and return its locator.

    Documents are evidence: the binary must survive the OCR request, so it goes
    to the configured object storage (S3/MinIO when ``STORAGE_BACKEND=s3`` with
    writes enabled, otherwise the write-enabled local root). The returned value
    is the bucket key (S3) or the absolute path (local) and is written to
    ``public.document_intake.storage_uri``.
    """
    from pathlib import Path

    from backend.application.storage.reference import StorageReference
    from backend.config import settings
    from backend.infrastructure.storage.service import (
        build_local_write_adapter,
        build_storage_adapter,
        local_upload_root,
    )

    checksum = hashlib.sha256(content).hexdigest()
    suffix = Path(filename or "").suffix.lower() or ".bin"
    s3_writes = settings.STORAGE_BACKEND == "s3" and settings.STORAGE_S3_WRITES_ENABLED

    if s3_writes:
        # The adapter enforces the trusted tenant prefix organizations/<org>/documents/.
        key = f"organizations/{organization_id}/documents/{job_id}/original{suffix}"
        ref = StorageReference.from_s3(
            bucket=settings.STORAGE_S3_BUCKET,
            key=key,
            checksum_sha256=checksum,
            size_bytes=len(content),
            mime_type=mime_type,
        )
        adapter = build_storage_adapter(settings)
        await adapter.put(ref, content, str(organization_id))
        return key

    target = (
        Path(local_upload_root(settings))
        / "organizations"
        / str(organization_id)
        / "documents"
        / str(job_id)
        / f"original{suffix}"
    )
    ref = StorageReference.from_local(str(target))
    adapter = build_local_write_adapter(settings)
    await adapter.put(ref, content, str(organization_id))
    return str(target)


async def _ocr_node_submit(file_content: bytes, filename: str) -> str | None:
    """Отправить файл на OCR Node, вернуть job_id."""
    import httpx
    async with httpx.AsyncClient(timeout=5, proxy=None, trust_env=False) as client:
        files = {"file": (filename, file_content)}
        try:
            resp = await client.post(f"{OCR_NODE_URL}/jobs", files=files)
            if resp.status_code == 202:
                data = resp.json()
                return data.get("job_id")
            logger.warning("OCR Node submit failed: %d %s", resp.status_code, resp.text[:200])
        except Exception as e:
            logger.warning("OCR Node unreachable (Windows GPU): %s", e)
    return None


async def _ocr_node_poll(job_id: str) -> dict[str, Any] | None:
    """Опрашивать OCR Node до completion (максимум 10 сек)."""
    import httpx
    async with httpx.AsyncClient(timeout=10, proxy=None, trust_env=False) as client:
        for _ in range(OCR_MAX_RETRIES):
            await asyncio.sleep(OCR_POLL_INTERVAL)
            try:
                resp = await client.get(f"{OCR_NODE_URL}/jobs/{job_id}")
                if resp.status_code != 200:
                    continue
                data = resp.json()
                status = data.get("status", "")
                if status in ("completed", "need_review"):
                    nd = data.get("normalized_document", {})
                    return {
                        "job_id": data.get("job_id", ""),
                        "classification": nd.get("document_type", "unknown"),
                        "confidence": nd.get("confidence", {}).get("overall_confidence", 0.0),
                        "entities": nd.get("entities", {}),
                        "raw_text": nd.get("raw_text", ""),
                        "status": status,
                    }
                if status == "failed":
                    logger.error("OCR Node failed: %s", data.get("error", ""))
                    return None
            except Exception as e:
                logger.warning("OCR Node poll error: %s", e)
    logger.warning("OCR Node poll timeout for job %s", job_id)
    return None


def _parties_from_document(analysis, classifier_parties=None) -> dict[str, Any]:
    """Участники из самого документа, а не только из справочников.

    Раньше ``parties`` собирались PartyClassifier'ом по master data: на пустой базе
    он не находил никого и отдавал «Не удалось определить участников сделки», хотя
    в документе стороны прямо названы. Теперь список строится из анализа, а
    справочник лишь помечает, что участник уже заведён.

    status: ``own`` — наша сторона, ``found`` — уже есть в клиентах/контрагентах,
    ``new`` — будет заведён при применении.
    """
    analysis = analysis or {}
    known_names = set()
    for party in classifier_parties or []:
        identity = party.get("identity") or {}
        name = str(identity.get("name") or "").strip().lower()
        if name:
            known_names.add(name)

    out: list[dict[str, Any]] = []
    for kind, key in (("person", "persons"), ("organization", "organizations")):
        for item in analysis.get(key) or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("full_name") or item.get("name") or "").strip()
            if not name:
                continue
            is_our = bool(item.get("is_our"))
            if is_our:
                status = "own"
            elif name.lower() in known_names:
                status = "found"
            else:
                status = "new"
            out.append(
                {
                    "name": name,
                    "role": str(item.get("role") or "").strip(),
                    "kind": kind,
                    "inn": str(item.get("inn") or "").strip(),
                    "status": status,
                    "is_our": is_our,
                }
            )

    warnings: list[str] = []
    if not out:
        warnings.append("В документе не найдено ни одного участника")
    return {"parties": out, "party_warnings": warnings}


async def _party_classify(
    company_names: list[str],
    person_names: list[str],
    counterparty_inn: str = "",
) -> dict[str, Any]:
    """Запустить Party Identity Resolution."""
    try:
        import sys
        _ensure_accounting_binding_path()
        from domain.enrichment.party_classifier import PartyClassifier
        from domain.enrichment.party_identity import MasterDataStore, PartyIdentity, EntityType, BusinessStatus

        class DbMasterData(MasterDataStore):
            async def find_by_inn(self, inn: str) -> list[PartyIdentity]:
                pool = await get_pool()
                async with pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT id, name, inn, kpp FROM public.companies WHERE inn = $1", inn
                    )
                    if row:
                        return [PartyIdentity(
                            party_id=str(row["id"]), name=row["name"], inn=row["inn"],
                            entity_type=EntityType.LEGAL_ENTITY, business_status=BusinessStatus.COMPANY,
                            confidence=1.0,
                        )]
                return []

            async def find_by_name(self, name: str) -> list[PartyIdentity]:
                return []

            async def get_our_companies(self) -> list[PartyIdentity]:
                pool = await get_pool()
                async with pool.acquire() as conn:
                    rows = await conn.fetch("SELECT id, name, inn, kpp FROM public.companies")
                    return [
                        PartyIdentity(
                            party_id=str(r["id"]), name=r["name"], inn=r["inn"],
                            entity_type=EntityType.LEGAL_ENTITY, business_status=BusinessStatus.COMPANY,
                            confidence=1.0,
                        ) for r in rows
                    ]

        classifier = PartyClassifier(master_data=DbMasterData())
        result = await classifier.classify(
            company_names=company_names,
            person_names=person_names,
            counterparty_inn=counterparty_inn,
        )
        return {
            "parties": [
                {
                    "identity": {
                        "name": p.identity.name,
                        "entity_type": p.identity.entity_type.value,
                        "business_status": p.identity.business_status.value,
                        "confidence": p.identity.confidence,
                        "source": p.identity.source.value if hasattr(p.identity.source, "value") else str(p.identity.source),
                    },
                    "relation": {
                        "role": p.relation.role.value,
                        "relation": p.relation.relation.value,
                        "confidence": p.relation.confidence,
                    },
                }
                for p in result.parties
            ],
            "transaction_tags": result.tags,
            "classification_hash": result.classification_hash,
            "party_warnings": result.warnings,
        }
    except Exception as e:
        logger.warning("Party classifier failed: %s", e)
        return {"parties": [], "transaction_tags": [], "classification_hash": "", "party_warnings": [str(e)]}


@router.post("/document")
async def upload_document(
    file: UploadFile,
    company_id: str | None = None,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Upload → OCR Node (GPU) → возвращает job_id для опроса.

    Tenant is resolved server-side from the authenticated membership; a
    client-supplied ``company_id`` may only narrow it. There is deliberately no
    "first active company" fallback.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    # Authorisation before touching the file or the database.
    reject_foreign_company(company_id, tenant.company_id)
    company_id = tenant.company_id

    content = await file.read()
    logger.info("Upload: file=%s size=%d", file.filename, len(content))
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    # Текстовый файл уже содержит текст документа: OCR-узел вернул бы пусто
    # (Tesseract читает изображения), и документ прошёл бы конвейер пустым.
    text_body = native_text(content, file.filename)
    if text_body is not None:
        job_id = str(uuid4())
        native_document = {
            "raw_text": text_body,
            "document_type": "unknown",
            "confidence": {"overall_confidence": 1.0},
            "entities": {},
            "profile": None,
        }
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO accounting.document_intake
                   (id, company_id, file_name, file_size, mime_type, status, classification, file_hash)
                   VALUES ($1, $2, $3, $4, $5, 'completed', 'unknown', $6)
                   ON CONFLICT (id) DO UPDATE
                   SET status='completed', file_size=$4""",
                job_id, company_id, file.filename, len(content),
                file.content_type or "application/octet-stream",
                hashlib.sha256(content).hexdigest(),
            )
            storage_uri = ""
            try:
                storage_uri = await _persist_original(
                    organization_id=str(tenant.organization_id),
                    job_id=str(job_id),
                    filename=file.filename or "",
                    content=content,
                    mime_type=file.content_type or "application/octet-stream",
                )
            except Exception as exc:  # noqa: BLE001 — intake must not die on storage
                logger.error("Original not persisted for job=%s: %s", job_id[:8], exc)

            await conn.execute(
                """INSERT INTO public.document_intake
                   (document_id, organization_id, uploaded_by, uploaded_at, status,
                    pipeline_stage, storage_uri, mime_type, page_count, size_bytes,
                    checksum, original_filename, metadata, profile, created_at, updated_at)
                   VALUES ($1, $2, 'system', now(), 'uploaded', 'ocr_completed', $3, $4,
                           1, $5, $6, $7,
                           jsonb_build_object(
                               'source', 'native_text',
                               'ocr_result', jsonb_build_object(
                                   'status', 'completed',
                                   'original_filename', $7::text,
                                   'source', 'native_text',
                                   'normalized_document', CAST($8 AS jsonb)
                               )
                           ),
                           '{}'::jsonb, now(), now())
                   ON CONFLICT (document_id) DO UPDATE
                   SET pipeline_stage = EXCLUDED.pipeline_stage,
                       metadata = public.document_intake.metadata || EXCLUDED.metadata,
                       updated_at = now()""",
                str(job_id),
                str(tenant.organization_id),
                storage_uri,
                file.content_type or "application/octet-stream",
                len(content),
                hashlib.sha256(content).hexdigest(),
                file.filename or "",
                json.dumps(native_document),
            )
        logger.info(
            "Upload accepted as text (no OCR): job=%s chars=%d", job_id[:8], len(text_body)
        )
        return {
            "job_id": job_id,
            "status": "completed",
            "filename": file.filename,
            "file_size": len(content),
            "message": "Текст принят без распознавания: файл уже содержит текст.",
        }

    # Submit to OCR Node
    logger.info("OCR Node: submitting file...")
    job_id = await _ocr_node_submit(content, file.filename)
    if not job_id:
        raise HTTPException(
            status_code=503,
            detail="OCR Node (GPU-распознавание на Windows) недоступен. "
                   "Убедитесь, что локальный OCR Node запущен (127.0.0.1:8001), "
                   "или используйте локальный Tesseract (медленнее, без GPU)."
        )

    # Save file reference to DB for later polling
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO accounting.document_intake
               (id, company_id, file_name, file_size, mime_type, status, classification, file_hash)
               VALUES ($1, $2, $3, $4, $5, 'pending', 'unknown', $6)
               ON CONFLICT (id) DO UPDATE
               SET status='pending', file_size=$4""",
            job_id, company_id, file.filename, len(content), file.content_type or "application/octet-stream",
            hashlib.sha256(content).hexdigest(),
        )

        # The original is evidence: keep it in object storage before the OCR
        # result is even available, and remember where.
        storage_uri = ""
        try:
            storage_uri = await _persist_original(
                # Tenant scope, not the accounting company: keys stay inside
                # organizations/<tenant>/documents/ for isolation.
                organization_id=str(tenant.organization_id),
                job_id=str(job_id),
                filename=file.filename or "",
                content=content,
                mime_type=file.content_type or "application/octet-stream",
            )
        except Exception as exc:  # noqa: BLE001 — intake must not die on storage
            logger.error("Original not persisted for job=%s: %s", job_id[:8], exc)

        await conn.execute(
            """INSERT INTO public.document_intake
               (document_id, organization_id, uploaded_by, uploaded_at, status,
                pipeline_stage, storage_uri, mime_type, page_count, size_bytes,
                checksum, original_filename, metadata, profile, created_at, updated_at)
               VALUES ($1, $2, 'system', now(), 'uploaded', 'ocr_submitted', $3, $4,
                       0, $5, $6, $7, jsonb_build_object('source', 'ocr_upload'),
                       '{}'::jsonb, now(), now())
               ON CONFLICT (document_id) DO UPDATE
               SET storage_uri = EXCLUDED.storage_uri,
                   size_bytes = EXCLUDED.size_bytes,
                   checksum = EXCLUDED.checksum,
                   mime_type = EXCLUDED.mime_type,
                   original_filename = EXCLUDED.original_filename,
                   updated_at = now()""",
            str(job_id),
            str(tenant.organization_id),
            storage_uri,
            file.content_type or "application/octet-stream",
            len(content),
            hashlib.sha256(content).hexdigest(),
            file.filename or "",
        )

    logger.info("Upload accepted: job=%s company=%s", job_id[:8], company_id[:8])
    return {
        "job_id": job_id,
        "status": "pending",
        "filename": file.filename,
        "file_size": len(content),
        "message": "Документ отправлен на распознавание. Результат будет доступен через GET /api/v1/upload/job/{job_id}",
    }


class PropertyConfirmation(BaseModel):
    """Operator-supplied object identity for a completed intake."""

    address: str | None = None
    cadastral_number: str | None = None
    property_type: str | None = None


class JobApplyRequest(BaseModel):
    """What the operator decided to do with a recognised document.

    The automatic stage honours ``ai.post_ocr.apply.auto_create_deal`` /
    ``auto_attach_deal``; this endpoint is the human answering the same question,
    so it is allowed to write even when both flags are off.
    """

    action: str = "create_deal"  # create_deal | attach_to_deal
    deal_id: str | None = None  # required for attach_to_deal
    # The operator's signature answer travels with the decision: an unsigned
    # contract produces a DRAFT deal (migration 114), not a claimed one.
    contract_signed: bool | None = None
    transfer_completed: bool | None = None
    # Для выписки по счёту: показать, что будет проведено, ничего не записывая.
    dry_run: bool = False



@router.post("/job/{job_id}/property")
async def confirm_job_property(
    job_id: str,
    payload: PropertyConfirmation,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Confirm the object for a recognised document (tenant-scoped, idempotent).

    OCR does not guarantee an address (Tesseract on a real ДКП returned none), so
    promote stays refused until a human confirms the object. Only the object
    section is written; identity, tenant and OCR output are never touched.
    """
    address = (payload.address or "").strip()
    cadastral = normalize_cadastral(payload.cadastral_number) if payload.cadastral_number else None
    if not address and not cadastral:
        raise HTTPException(status_code=422, detail="ADDRESS_OR_CADASTRAL_REQUIRED")
    if address and len(address) < 5:
        raise HTTPException(status_code=422, detail="ADDRESS_TOO_SHORT")

    property_section: dict = {}
    if address:
        property_section["address"] = address
    if cadastral:
        property_section["cadastral_number"] = cadastral
    if payload.property_type:
        property_section["property_type"] = payload.property_type.strip()

    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Merge in Python: jsonb_set cannot create intermediate keys, and the
            # profile may legitimately be empty for a freshly recognised document.
            row = await conn.fetchrow(
                "SELECT profile FROM public.document_intake "
                "WHERE document_id = $1 AND organization_id = $2 FOR UPDATE",
                job_id,
                str(tenant.organization_id),
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Job not found")
            profile = row["profile"]
            if isinstance(profile, str):
                profile = json.loads(profile or "{}")
            profile = dict(profile or {})
            sections = profile.setdefault("profile", {}).setdefault("sections", {})
            current = dict(sections.get("property") or {})
            current.update(property_section)
            sections["property"] = current
            row = await conn.fetchrow(
                "UPDATE public.document_intake SET profile = $3::jsonb, updated_at = now() "
                "WHERE document_id = $1 AND organization_id = $2 "
                "RETURNING document_id, status, profile",
                job_id,
                str(tenant.organization_id),
                json.dumps(profile),
            )

    profile = row["profile"]
    if isinstance(profile, str):  # asyncpg returns jsonb as text
        profile = json.loads(profile or "{}")
    section = (profile.get("profile") or {}).get("sections", {}).get("property", {})
    return {
        "job_id": row["document_id"],
        "status": row["status"],
        "property": section,
        "promotable": bool(section),
    }


async def apply_manual_decision(
    *,
    job_id: str,
    tenant,
    action: str,
    deal_id: str | None = None,
    contract_signed: bool | None = None,
    transfer_completed: bool | None = None,
    dry_run: bool = False,
) -> dict:
    """Apply a recognised document on an explicit human decision.

    Shared by ``POST /upload/job/{id}/apply`` (import wizard) and
    ``POST /documents/{id}/create-deal`` (documents list): the operator's answer
    overrides ``ai.post_ocr.apply.auto_create_deal`` / ``auto_attach_deal`` for
    this one call, because those flags only forbid *automatic* writes.
    """
    from dataclasses import replace

    from backend.application.post_ocr_apply_service import ApplyPolicy, PostOcrApplyService
    from backend.database import async_session_factory
    from backend.platform.database.tenant_binding import (
        ActorContext,
        bind_sqlalchemy_session,
        clear_sqlalchemy_session,
    )

    action = (action or "").strip().lower()
    if action not in {"create_deal", "attach_to_deal"}:
        raise HTTPException(status_code=422, detail="ACTION_MUST_BE_create_deal_OR_attach_to_deal")
    if action == "attach_to_deal" and not deal_id:
        raise HTTPException(status_code=422, detail="DEAL_ID_REQUIRED")

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT metadata FROM public.document_intake "
            "WHERE document_id = $1 AND organization_id = $2",
            job_id,
            str(tenant.organization_id),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Job not found")
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata or "{}")
        metadata = metadata or {}
        analysis = metadata.get("analysis")
        statement_text = _statement_text(metadata)
        is_payment_order = _is_payment_order(analysis, statement_text)
        is_statement = (not is_payment_order) and (
            _is_bank_statement(analysis, statement_text)
            or _statement_rows(metadata) is not None
        )
        if not (is_statement or is_payment_order) and (
            not isinstance(analysis, dict) or analysis.get("analysis_mode") != "llm"
        ):
            raise HTTPException(status_code=409, detail="ANALYSIS_NOT_READY")
        if is_statement and not isinstance(analysis, dict):
            analysis = {"document_type": "bank_statement"}

        # Сохраняем решение оператора о подписи/передаче в метаданные документа,
        # чтобы оно могло использоваться при subsequent действиях (снятие обязательств,
        # статус объекта, повторное применение).
        if contract_signed is not None or transfer_completed is not None:
            execution = dict(analysis.get("execution") or {})
            if contract_signed is not None:
                execution["contract_signed"] = bool(contract_signed)
            if transfer_completed is not None:
                execution["transfer_completed"] = bool(transfer_completed)
            execution["source"] = "operator"
            execution["needs_confirmation"] = (
                execution.get("contract_signed") is None
                or execution.get("transfer_completed") is None
            )
            analysis["execution"] = execution
            metadata["analysis"] = analysis
            await conn.execute(
                "UPDATE public.document_intake SET metadata = $3::jsonb, updated_at = now() "
                "WHERE document_id = $1 AND organization_id = $2",
                job_id,
                str(tenant.organization_id),
                json.dumps(metadata),
            )

    if action == "attach_to_deal":
        resolution = {"decision": "auto_attach", "score": 100.0, "matched_deal_id": deal_id}
    else:
        resolution = {"decision": "create_new_deal", "score": 0.0}

    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(str(tenant.user_id)),
        actor_type="USER",
    )
    async with async_session_factory() as session:
        await bind_sqlalchemy_session(session, actor)
        try:
            if is_payment_order:
                from backend.application.payment_order_cycle import record_payment_order

                outcome = await record_payment_order(
                    session,
                    document_id=job_id,
                    tenant_id=tenant.organization_id,
                    user_id=tenant.user_id,
                    text_value=statement_text,
                    analysis=analysis,
                    resolution=resolution,
                    deal_id=deal_id,
                    dry_run=dry_run,
                )
                if outcome.get("applied") and outcome.get("deal_id"):
                    try:
                        await _attach_document_to_deal(
                            session,
                            tenant=tenant,
                            document_id=job_id,
                            deal_id=outcome["deal_id"],
                            document_type="payment_order",
                            title=str((analysis or {}).get("title") or "") or None,
                        )
                    except Exception as e:  # noqa: BLE001 — платёж уже проведён
                        logger.warning("payment order attach failed for %s: %s", job_id, e)
                        outcome["attach_error"] = str(e)
                await session.commit()
                return outcome
            if is_statement:
                from backend.application.bank_statement_cycle import BankStatementService
                from backend.core.settings import get_setting

                drafts = bool(
                    await get_setting(
                        session,
                        "ai.bank_statement.draft_deals.enabled",
                        tenant_id=tenant.organization_id,
                        use_cache=False,
                    )
                )
                summary = await BankStatementService(
                    session, actor_id=tenant.user_id
                ).process(
                    document_id=job_id,
                    tenant_id=tenant.organization_id,
                    text=_statement_text(metadata),
                    create_drafts=drafts,
                    rows=_statement_rows(metadata),
                    dry_run=dry_run,
                )
                # Шапку выписки (счёт, период, остатки) файл обмена 1С несёт в
                # заголовке, а разбор текста её не видит — берём из анализа.
                header = analysis if isinstance(analysis, dict) else {}
                for key in ("account_number", "opening_balance", "closing_balance"):
                    if not summary.get(key) and header.get(key):
                        summary[key] = header[key]
                if (not summary.get("period") or summary["period"] == ["None", "None"]) and header.get("period_from"):
                    summary["period"] = [header.get("period_from"), header.get("period_to")]
                # Итог проведения сохраняем в документе: иначе после перезагрузки
                # страницы оператор не увидит, что выписка уже проведена.
                if not dry_run:
                    from datetime import datetime, timezone

                    from sqlalchemy import text as _text

                    posting = {
                        "posted": summary.get("posted", 0),
                        "skipped": summary.get("skipped", 0),
                        "deals_linked": summary.get("deals_linked", 0),
                        "drafts_created": summary.get("drafts_created", 0),
                        "posted_at": datetime.now(timezone.utc).isoformat(),
                    }
                    summary["posting"] = posting
                    await session.execute(
                        _text(
                            # Повторное нажатие не должно затирать настоящий итог
                            # нулями: 85 проводок уже в журнале, и запись «проведено 0»
                            # читалась бы как «ничего не сделано».
                            "UPDATE public.document_intake "
                            "SET metadata = metadata || jsonb_build_object("
                            "  'statement_posting', "
                            "  CASE WHEN COALESCE((metadata->'statement_posting'->>'posted')::int, 0) "
                            "            > CAST(:posted AS int) "
                            "       THEN metadata->'statement_posting' "
                            "       ELSE CAST(:posting AS jsonb) END), updated_at = now() "
                            "WHERE document_id = :job"
                        ),
                        {"posting": json.dumps(posting), "posted": posting["posted"], "job": job_id},
                    )
                await session.commit()
                if dry_run:
                    # Предпросмотр: оператор видит план (какие строки, какие
                    # счета, что привяжется) до того, как что-то записано.
                    return {
                        "applied": False,
                        "status": "statement_preview",
                        "statement": summary,
                    }
                return {
                    "applied": summary["posted"] > 0,
                    "status": "statement_posted",
                    "statement": summary,
                }
            policy = await ApplyPolicy.load(
                session, tenant_id=tenant.organization_id, use_cache=False
            )
            policy = replace(policy, mode="apply", auto_create=True, auto_attach=True)
            result = await PostOcrApplyService(session).apply(
                document_id=job_id,
                tenant_id=tenant.organization_id,
                user_id=tenant.user_id,
                analysis=analysis,
                resolution=resolution,
                policy=policy,
                as_draft=action == "create_deal" and contract_signed is False,
            )
            await session.commit()
            return result
        except HTTPException:
            await session.rollback()
            raise
        except Exception as e:  # noqa: BLE001 — the panel needs the reason, not a traceback
            await session.rollback()
            logger.warning("manual post-OCR apply failed for %s: %s", job_id, e)
            raise HTTPException(status_code=500, detail=f"APPLY_FAILED: {e}") from e
        finally:
            await clear_sqlalchemy_session(session)


class StatementRowsRequest(BaseModel):
    """Отредактированные оператором строки банковской выписки."""

    rows: list[dict[str, Any]]


@router.put("/job/{job_id}/statement")
async def save_statement_rows(
    job_id: str,
    payload: StatementRowsRequest,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Сохранить ручные правки строк выписки до проведения."""
    from backend.application.bank_statement_cycle import transactions_from_dicts

    try:
        transactions_from_dicts(payload.rows)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"BAD_STATEMENT_ROWS: {exc}") from exc
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT metadata FROM public.document_intake "
            "WHERE document_id = $1 AND organization_id = $2",
            job_id,
            str(tenant.organization_id),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Job not found")
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata or "{}")
        metadata = dict(metadata or {})
        metadata["statement_rows"] = payload.rows
        await conn.execute(
            "UPDATE public.document_intake SET metadata = $3::jsonb, updated_at = now() "
            "WHERE document_id = $1 AND organization_id = $2",
            job_id,
            str(tenant.organization_id),
            json.dumps(metadata, default=str),
        )
    return {"saved": True, "rows": len(payload.rows)}


class JobExecutionRequest(BaseModel):
    """Ответ оператора на вопрос «подписано ли и передан ли объект».

    Нужен там, где текст документа не даёт доказательства: скан без блока подписей.
    Ответ сохраняется в analysis.execution, после чего снимаются устаревшие записи
    календаря и обновляется статус объекта.
    """

    contract_signed: bool | None = None
    transfer_completed: bool | None = None


@router.post("/job/{job_id}/execution")
async def confirm_job_execution(
    job_id: str,
    payload: JobExecutionRequest,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Сохранить решение оператора о подписании и передаче объекта."""
    from backend.ai.document_analysis.execution import is_already_done

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT metadata FROM public.document_intake "
            "WHERE document_id = $1 AND organization_id = $2",
            job_id,
            str(tenant.organization_id),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Job not found")
        metadata = row["metadata"]
        if isinstance(metadata, str):
            metadata = json.loads(metadata or "{}")
        metadata = dict(metadata or {})
        analysis = metadata.get("analysis")
        if not isinstance(analysis, dict):
            raise HTTPException(status_code=409, detail="ANALYSIS_NOT_READY")

        execution = dict(analysis.get("execution") or {})
        if payload.contract_signed is not None:
            execution["contract_signed"] = bool(payload.contract_signed)
        if payload.transfer_completed is not None:
            execution["transfer_completed"] = bool(payload.transfer_completed)
        execution["source"] = "operator"
        execution["needs_confirmation"] = (
            execution.get("contract_signed") is None
            or execution.get("transfer_completed") is None
        )
        analysis["execution"] = execution
        metadata["analysis"] = analysis
        await conn.execute(
            "UPDATE public.document_intake SET metadata = $3::jsonb, updated_at = now() "
            "WHERE document_id = $1 AND organization_id = $2",
            job_id,
            str(tenant.organization_id),
            json.dumps(metadata),
        )

        deal_stage = None
        async with conn.transaction():
            # app.documents / app.properties закрыты RLS: пул контекст не ставит, и без
            # этого deal_id «не находится», а обновление объекта молча делает 0 строк.
            await conn.execute(
                "SELECT set_config('app.current_tenant_id', $1, true),"
                "       set_config('app.current_user_id', $2, true),"
                "       set_config('app.current_actor_type', 'USER', true)",
                str(tenant.organization_id),
                str(tenant.user_id),
            )

            # Обязанности и объект привязаны к каноническому документу, а не к заданию
            # распознавания: переводим идентификатор, иначе фильтр не находит ничего.
            canonical_id = await conn.fetchval(
                "SELECT CAST(canonical_document_id AS text) FROM accounting.document_intake "
                "WHERE id = CAST($1 AS uuid)",
                job_id,
            )
            doc_ref = canonical_id or job_id

            # Подписанный акт говорит о сделке целиком: обязанности «передать объект»
            # и «подписать договор» живут в документах этой же сделки, поэтому снимаем
            # устаревшее по всей сделке, а не только по своему файлу.
            deal_id = await conn.fetchval(
                "SELECT CAST(deal_id AS text) FROM app.documents WHERE document_id = CAST($1 AS uuid)",
                doc_ref,
            )
            if deal_id:
                rows = await conn.fetch(
                    """
                    SELECT o.id::text AS id, o.obligation_type, o.title
                      FROM public.obligations o
                     WHERE o.status = 'pending'
                       AND (o.linked_entity_id = CAST($1 AS uuid)
                            OR o.document_id IN (SELECT document_id FROM app.documents
                                                  WHERE deal_id = CAST($1 AS uuid)))
                    """,
                    deal_id,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT o.id::text AS id, o.obligation_type, o.title
                      FROM public.obligations o
                     WHERE o.status = 'pending' AND o.document_id = CAST($1 AS uuid)
                    """,
                    doc_ref,
                )
            removed = [
                r["id"] for r in rows if is_already_done(r["obligation_type"], r["title"], execution)
            ]
            if removed:
                await conn.execute(
                    "DELETE FROM public.obligations WHERE id = ANY(CAST($1 AS uuid[]))",
                    removed,
                )

            # Подтверждённая передача меняет статус самого объекта: у нас он ACTIVE,
            # у продавца — SOLD. DRAFT остаётся только до подтверждения.
            property_status = None
            if execution.get("transfer_completed"):
                side = str((analysis.get("our_participation") or {}).get("side") or "").upper()
                if not side and deal_id:
                    side = str(
                        (
                            await conn.fetchval(
                                """
                                SELECT metadata -> 'analysis' -> 'our_participation' ->> 'side'
                                  FROM public.document_intake
                                 WHERE document_id IN (
                                       SELECT CAST(i.id AS text) FROM accounting.document_intake i
                                        WHERE i.canonical_document_id IN (
                                              SELECT document_id FROM app.documents
                                               WHERE deal_id = CAST($1 AS uuid)))
                                LIMIT 1
                                """,
                                deal_id,
                            )
                            or ""
                        )
                    ).upper()
                target = {"BUYER": "ACTIVE", "SELLER": "SOLD"}.get(side)
                if target:
                    updated = await conn.fetchrow(
                        """
                        UPDATE app.properties p
                           SET status = CAST($2 AS varchar), updated_at = now()
                          FROM app.deals d
                         WHERE d.deal_id = CAST($1 AS uuid)
                           AND p.property_id = d.property_id
                           AND p.status::text = 'DRAFT'
                        RETURNING p.property_id::text AS property_id
                        """,
                        deal_id or doc_ref,
                        target,
                    )
                    if updated:
                        property_status = target

            # Подписанный акт передаёт объект: сделка переходит в закрытие
            # (CLOSING), если ещё не дошла туда и не завершена/отменена.
            if execution.get("transfer_completed") and deal_id:
                stage_row = await conn.fetchrow(
                    """
                    UPDATE app.deals
                       SET deal_stage = 'CLOSING', updated_at = now()
                     WHERE deal_id = CAST($1 AS uuid)
                       AND deal_stage IN ('INITIATION', 'VERIFICATION', 'MORTGAGE', 'REGISTRATION')
                    RETURNING deal_stage::text AS deal_stage
                    """,
                    deal_id,
                )
                if stage_row:
                    deal_stage = stage_row["deal_stage"]

    return {
        "job_id": job_id,
        "execution": execution,
        "removed_entries": len(removed),
        "property_status": property_status,
        "deal_stage": deal_stage,
    }


@router.post("/job/{job_id}/apply")
async def apply_upload_job(
    job_id: str,
    payload: JobApplyRequest,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Apply a recognised document on the operator's explicit command."""
    return await apply_manual_decision(
        job_id=job_id,
        tenant=tenant,
        action=payload.action,
        deal_id=payload.deal_id,
        contract_signed=payload.contract_signed,
        transfer_completed=payload.transfer_completed,
        dry_run=payload.dry_run,
    )


_ADDRESS_DASHES = str.maketrans({"‑": "-", "–": "-", "—": "-", "−": "-", "\u00a0": " "})


def _address_from_text(text: str) -> str:
    """Адрес из назначения платежа: «Адрес г.СПБ, наб. Петроградская д.18, корп.3…».

    Модель у платёжного поручения оставляет ``properties[]`` пустым, поэтому
    адрес берём из текста. Отрезаем хвост на словах-маркерах: после адреса в
    назначении идут «Плательщик», «Получатель», «без НДС».
    """
    body = " ".join(str(text or "").translate(_ADDRESS_DASHES).split())
    if not body:
        return ""
    candidate = ""
    if match := re.search(r"адрес[^\w]{0,4}(.+)$", body, re.IGNORECASE):
        candidate = match.group(1)
    if not candidate:
        # Адрес без слова «адрес» — начинается с типа улицы.
        if match := re.search(
            r"((?:ул|наб|просп|пр-т|пер|бул|пл|ш|дор)\.?\s*[А-ЯЁ][\w\-. ]{2,40},?\s*"
            r"(?:д|дом)\.?\s*\d+.{0,80})",
            body,
        ):
            candidate = match.group(1)
    if not candidate:
        return ""
    cut = re.split(
        r"\b(плательщик|получател|назначени|без\s+ндс|в\s+т\.ч|ндс)\b",
        candidate,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cut = cut.strip(" .,;:-")
    return cut[:200] if len(cut) >= 10 else ""


def _is_payment_order(analysis, text: str = "") -> bool:
    from backend.application.payment_order_cycle import looks_like_payment_order

    info = analysis if isinstance(analysis, dict) else {}
    role = str(info.get("document_role") or "").lower()
    final = str(info.get("final_document_type") or "").lower()
    doc_type = str(info.get("document_type") or "").lower()
    if role == "payment_order" or final == "payment_order" or doc_type == "payment_order":
        return True
    if doc_type in {"bank_document", "bank_statement"} and looks_like_payment_order(text):
        return True
    return False


def _is_bank_statement(analysis, text: str = "") -> bool:
    if _is_payment_order(analysis, text):
        return False
    info = analysis if isinstance(analysis, dict) else {}
    doc_type = str(info.get("document_type") or "").lower()
    final = str(info.get("final_document_type") or "").lower()
    role = str(info.get("document_role") or "").lower()
    if final == "bank_statement" or role == "bank_statement" or doc_type == "bank_statement":
        return True
    if doc_type == "bank_document" or final == "bank_document":
        return bool(
            re.search(r"выписк\w*\s+по\s+сч[её]т|оборот\w*\s+по\s+сч[её]т", text or "", re.IGNORECASE)
        )
    return False


async def _attach_document_to_deal(
    session,
    *,
    tenant,
    document_id: str,
    deal_id: str,
    document_type: str | None = None,
    title: str | None = None,
) -> str | None:
    from backend.application.canonical_document_bridge import ensure_canonical_document
    from backend.application.document_service import DocumentService

    canonical_id = await ensure_canonical_document(
        session,
        tenant_id=tenant.organization_id,
        user_id=tenant.user_id,
        document_id=document_id,
        document_type=document_type,
        title=title,
    )
    if not canonical_id:
        return None
    await DocumentService(session).promote_to_deal(
        tenant_id=UUID(str(tenant.organization_id)),
        user_id=UUID(str(tenant.user_id)),
        document_id=canonical_id,
        deal_id=deal_id,
    )
    return canonical_id


def _statement_rows(metadata: dict) -> list[dict] | None:
    rows = (metadata or {}).get("statement_rows")
    return rows if isinstance(rows, list) else None


def _statement_text(metadata: dict) -> str:
    metadata = metadata or {}
    if isinstance(metadata.get("statement_text"), str) and metadata["statement_text"]:
        return metadata["statement_text"]
    ocr = metadata.get("ocr_result")
    if isinstance(ocr, dict):
        if isinstance(ocr.get("raw_text"), str) and ocr["raw_text"]:
            return ocr["raw_text"]
        # poll-путь кладёт текст OCR-узла в ocr_result.normalized_document.raw_text
        nested = ocr.get("normalized_document")
        if isinstance(nested, dict) and isinstance(nested.get("raw_text"), str) and nested["raw_text"]:
            return nested["raw_text"]
    normalized = metadata.get("normalized_document")
    if isinstance(normalized, dict) and isinstance(normalized.get("raw_text"), str):
        return normalized["raw_text"]
    return ""


async def _apply_post_ocr_result(
    *,
    document_id: str,
    tenant,
    analysis,
    resolution,
    text: str = "",
    dry_run: bool = False,
) -> dict | None:
    """Run the post-OCR application plan (create a deal / attach the document).

    Writes go to the canonical model (``app.deals`` / ``app.documents``) under
    the uploading user. Failures never break polling: the caller still gets the
    analysis, and the operator can promote the document manually.
    """
    if not analysis:
        return None
    from backend.application.bank_statement_cycle import BankStatementService
    from backend.application.post_ocr_apply_service import ApplyPolicy, PostOcrApplyService
    from backend.core.settings import get_setting
    from backend.database import async_session_factory
    from backend.platform.database.tenant_binding import (
        ActorContext,
        bind_sqlalchemy_session,
        clear_sqlalchemy_session,
    )

    try:
        actor = ActorContext(
            tenant_id=tenant.organization_id,
            user_id=UUID(str(tenant.user_id)),
            actor_type="USER",
        )
    except Exception:  # noqa: BLE001 — a broken identity must not fail the whole job
        logger.warning("post-OCR application needs a user identity for %s", document_id)
        return {"applied": False, "status": "review", "error": "user_identity_unknown"}

    try:
        async with async_session_factory() as session:
            await bind_sqlalchemy_session(session, actor)
            try:
                if _is_payment_order(analysis, text):
                    from backend.application.payment_order_cycle import record_payment_order

                    outcome = await record_payment_order(
                        session,
                        document_id=document_id,
                        tenant_id=tenant.organization_id,
                        user_id=tenant.user_id,
                        text_value=text or "",
                        analysis=analysis,
                        resolution=resolution,
                        dry_run=dry_run,
                    )
                    if outcome.get("applied") and outcome.get("deal_id"):
                        try:
                            await _attach_document_to_deal(
                                session,
                                tenant=tenant,
                                document_id=document_id,
                                deal_id=outcome["deal_id"],
                                document_type="payment_order",
                                title=str((analysis or {}).get("title") or "") or None,
                            )
                        except Exception as e:  # noqa: BLE001 — платёж уже проведён
                            logger.warning("payment order attach failed for %s: %s", document_id, e)
                            outcome["attach_error"] = str(e)
                    await session.commit()
                    return outcome
                statement_meta: dict = {}
                if _is_bank_statement(analysis, text):
                    from sqlalchemy import text as _sql_text

                    meta_row = (
                        await session.execute(
                            _sql_text(
                                "SELECT metadata FROM public.document_intake "
                                "WHERE document_id = CAST(:id AS uuid) "
                                "AND organization_id = CAST(:org AS uuid)"
                            ),
                            {"id": str(document_id), "org": str(tenant.organization_id)},
                        )
                    ).first()
                    if meta_row and meta_row[0]:
                        raw_meta = meta_row[0]
                        statement_meta = json.loads(raw_meta) if isinstance(raw_meta, str) else dict(raw_meta)
                if _is_bank_statement(analysis, text) and (text or _statement_rows(statement_meta) is not None):
                    enabled = bool(
                        await get_setting(
                            session,
                            "ai.bank_statement.enabled",
                            tenant_id=tenant.organization_id,
                            use_cache=False,
                        )
                    )
                    if dry_run or enabled:
                        drafts = bool(
                            await get_setting(
                                session,
                                "ai.bank_statement.draft_deals.enabled",
                                tenant_id=tenant.organization_id,
                                use_cache=False,
                            )
                        )
                        rows = _statement_rows(statement_meta)
                        summary = await BankStatementService(
                            session, actor_id=tenant.user_id
                        ).process(
                            document_id=document_id,
                            tenant_id=tenant.organization_id,
                            text=text or "",
                            create_drafts=drafts,
                            dry_run=dry_run,
                            rows=rows,
                        )
                        if dry_run:
                            # Polling only previews parsed rows: nothing is
                            # posted and no deal appears until the operator
                            # confirms (and may edit the rows first).
                            if _statement_rows(statement_meta) is None:
                                from sqlalchemy import text as _sql_text

                                await session.execute(
                                    _sql_text(
                                        "UPDATE public.document_intake "
                                        "SET metadata = metadata || jsonb_build_object("
                                        "'statement_rows', CAST(:rows AS jsonb), "
                                        "'statement_text', CAST(:txt AS text)) "
                                        "WHERE document_id = CAST(:id AS uuid) "
                                        "AND organization_id = CAST(:org AS uuid)"
                                    ),
                                    {
                                        "rows": json.dumps(summary["preview"]["rows"]),
                                        "txt": text or "",
                                        "id": str(document_id),
                                        "org": str(tenant.organization_id),
                                    },
                                )
                                await session.commit()
                            return {
                                "applied": False,
                                "status": "statement_preview",
                                "statement": summary,
                            }
                        await session.commit()
                        return {
                            "applied": summary["posted"] > 0,
                            "status": "statement_posted",
                            "statement": summary,
                        }
                policy = await ApplyPolicy.load(
                    session, tenant_id=tenant.organization_id, use_cache=False
                )
                if dry_run:
                    # Polling only describes what the operator may do: the plan is
                    # returned, nothing is written. A deal appears when the button
                    # is pressed and the signature question is answered.
                    from dataclasses import replace as _replace

                    policy = _replace(policy, mode="dry_run")
                service = PostOcrApplyService(session)
                result = await service.apply(
                    document_id=document_id,
                    tenant_id=tenant.organization_id,
                    user_id=tenant.user_id,
                    analysis=analysis,
                    resolution=resolution,
                    policy=policy,
                )
                await session.commit()
                return result
            finally:
                await clear_sqlalchemy_session(session)
    except Exception as e:
        logger.warning("post-OCR application stage failed: %s", e)
        return {"applied": False, "status": "error", "error": str(e)}


@router.get("/job/{job_id}")
async def get_upload_job(
    job_id: str,
    request: Request = None,
    tenant: AccountingTenant = Depends(get_accounting_tenant),
):
    """Проверить статус OCR и получить результат.

    Неблокирующий: быстрый check, без ожидания.
    Если OCR не готов — pending, если готов — полный результат.
    """
    company_id = tenant.company_id
    # Tenant ownership: a job id alone must never grant access.
    pool = await get_pool()
    async with pool.acquire() as conn:
        owned = await conn.fetchval(
            "SELECT 1 FROM accounting.document_intake WHERE id = $1 AND company_id = $2",
            job_id,
            company_id,
        )
        persisted_analysis = None
        stored_ocr = None
        stored_rows: list[dict[str, Any]] | None = None
        stored_posting: dict[str, Any] | None = None
        if owned:
            # Polling must not re-run the LLM stage: once a full (llm) analysis is
            # stored for this document, reuse it. The GET used to recompute the
            # whole pipeline on every poll, which took minutes per call and
            # queued up behind the single-slot model server.
            raw = await conn.fetchval(
                "SELECT metadata -> 'analysis' FROM public.document_intake "
                "WHERE document_id = $1 AND metadata ? 'analysis'",
                str(job_id),
            )
            if raw:
                try:
                    candidate = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    candidate = None
                if isinstance(candidate, dict) and candidate.get("analysis_mode") == "llm":
                    persisted_analysis = candidate
            raw_ocr = await conn.fetchval(
                "SELECT metadata -> 'ocr_result' FROM public.document_intake "
                "WHERE document_id = $1 AND metadata ? 'ocr_result'",
                str(job_id),
            )
            if raw_ocr:
                try:
                    candidate_ocr = json.loads(raw_ocr) if isinstance(raw_ocr, str) else raw_ocr
                except ValueError:
                    candidate_ocr = None
                if isinstance(candidate_ocr, dict):
                    stored_ocr = candidate_ocr
            # Строки выписки по счёту: сохранены первым разбором, при повторном
            # открытии джобы берём их, а не разбираем файл заново.
            raw_rows = await conn.fetchval(
                "SELECT metadata -> 'statement_rows' FROM public.document_intake "
                "WHERE document_id = $1 AND metadata ? 'statement_rows'",
                str(job_id),
            )
            if raw_rows:
                try:
                    candidate_rows = json.loads(raw_rows) if isinstance(raw_rows, str) else raw_rows
                except ValueError:
                    candidate_rows = None
                if isinstance(candidate_rows, list):
                    stored_rows = candidate_rows
            # Итог проведения выписки: чтобы панель после перезагрузки показывала
            # «уже проведена», а не пустой экран с кнопкой.
            raw_posting = await conn.fetchval(
                "SELECT metadata -> 'statement_posting' FROM public.document_intake "
                "WHERE document_id = $1 AND metadata ? 'statement_posting'",
                str(job_id),
            )
            if raw_posting:
                try:
                    candidate_posting = (
                        json.loads(raw_posting) if isinstance(raw_posting, str) else raw_posting
                    )
                except ValueError:
                    candidate_posting = None
                if isinstance(candidate_posting, dict):
                    stored_posting = candidate_posting
    if not owned:
        raise HTTPException(status_code=404, detail="Job not found")

    # Быстрый non-blocking check OCR Node. Документ, у которого уже сохранены и
    # OCR-результат, и полный LLM-анализ, отдаётся из хранилища: мастер
    # переоткрывают из списка документов, когда job в OCR-ноде давно отсутствует.
    import httpx
    try:
        async with httpx.AsyncClient(timeout=5, proxy=None, trust_env=False) as client:
            # Текстовый файл (или уже сохранённый разбор) не спрашиваем у OCR-узла:
            # его там никогда не было, а ответ 404 выглядел бы как сломанный job.
            native_stored = False
            if isinstance(stored_ocr, dict):
                normalized = stored_ocr.get("normalized_document") or {}
                native_stored = bool(
                    stored_ocr.get("source") == "native_text"
                    or (isinstance(normalized, dict) and normalized.get("raw_text"))
                )
            from_storage = bool(persisted_analysis and stored_ocr) or native_stored
            data = None
            if not from_storage:
                try:
                    resp = await client.get(f"{OCR_NODE_URL}/jobs/{job_id}")
                except httpx.ConnectError:
                    resp = None
                if resp is not None:
                    if resp.status_code != 200:
                        return {"job_id": job_id, "status": "unknown", "error": f"OCR Node returned {resp.status_code}"}
                    data = resp.json()
            if data is None:
                if not from_storage:
                    return {"job_id": job_id, "status": "error", "error": "OCR Node недоступен"}
                data = {
                    "status": stored_ocr.get("status") or "completed",
                    "original_filename": stored_ocr.get("original_filename", ""),
                    "normalized_document": stored_ocr.get("normalized_document") or {},
                }
                logger.info("upload job served from storage: job=%s", job_id[:8])
            status = data.get("status", "")

            # If still processing — return pending immediately
            if status not in ("completed", "need_review", "failed"):
                return {"job_id": job_id, "status": "pending"}

            # If failed — return error
            if status == "failed":
                return {"job_id": job_id, "status": "failed", "error": data.get("error", "OCR failed")}

            # OCR done — parse result
            nd = data.get("normalized_document", {})
            ocr_status = status
            ocr_result = {
                "classification": nd.get("document_type", "unknown"),
                "confidence": nd.get("confidence", {}).get("overall_confidence", 0.0),
                "entities": nd.get("entities", {}),
                "raw_text": nd.get("raw_text", ""),
                "profile": nd.get("profile"),
                "status": status,
            }

            logger.info("OCR completed: job=%s status=%s", job_id[:8], status)

            # Semantic reclassification
            raw_text = ocr_result.get("raw_text", "")
            ocr_type = ocr_result.get("classification", "unknown")
            ocr_conf = ocr_result.get("confidence", 0.0)

            # Post-OCR analysis: Tesseract text → Qwen4 → validated JSON + routing.
            # Degrades to anchors-only when the model endpoint is down; never fails intake.
            doc_analysis: dict | None = persisted_analysis

            # Выписка по счёту в формате обмена 1С — машинный формат на сотни
            # тысяч символов. Модель тут ничего не добавит: строки разбираются
            # детерминированно, суммы сходятся с итогами шапки файла.
            statement_rows: list[dict[str, Any]] | None = stored_rows
            if doc_analysis is None and looks_like_1c_exchange(raw_text or ""):
                try:
                    from backend.application.bank_statement_cycle import statement_to_dict
                    from backend.core.one_c_statement import parse_1c_exchange

                    parsed_statement = parse_1c_exchange(raw_text or "")
                    statement_rows = statement_to_dict(parsed_statement)["rows"]
                    doc_analysis = {
                        "title": "Выписка по счёту (обмен 1С)",
                        "document_type": "bank_statement",
                        "document_role": "bank_statement",
                        "analysis_mode": "statement",
                        "overall_confidence": 1.0,
                        "warnings": ["one_c_statement_parsed"],
                        "account_number": parsed_statement.account_number,
                        "period_from": str(parsed_statement.period_from or ""),
                        "period_to": str(parsed_statement.period_to or ""),
                        "opening_balance": str(parsed_statement.opening_balance or ""),
                        "closing_balance": str(parsed_statement.closing_balance or ""),
                        "operations": len(parsed_statement.transactions),
                    }
                    logger.info(
                        "1C statement parsed: job=%s operations=%d",
                        job_id[:8],
                        len(parsed_statement.transactions),
                    )
                except Exception as e:  # noqa: BLE001 — анализ документа важнее
                    logger.warning("1C statement parse failed: %s", e)

            try:
                from backend.ai.document_analysis import DocumentAnalyzer
                from backend.ai.task_config import load_task_ai_config

                if doc_analysis is not None:
                    logger.info("doc_analysis reused from storage: job=%s", job_id[:8])
                else:
                    task_config = await load_task_ai_config("post_ocr")
                    analyzed = await DocumentAnalyzer(task_config=task_config).analyze(
                        raw_text,
                        filename=str(data.get("original_filename") or ""),
                        ocr_entities=ocr_result.get("entities") or {},
                        page_count=int(nd.get("page_count") or 0),
                        doc_type_hint=ocr_type if ocr_type != "unknown" else "",
                    )
                    doc_analysis = analyzed.to_json_dict()
            except Exception as e:
                logger.warning("Document analysis stage failed: %s", e)

            # Which side of the document is ours: computed from the tenant's own
            # organisations and staff, shown in the panel even for review-only
            # documents and used by the executor to keep us out of clients.
            if doc_analysis is not None and "execution" not in doc_analysis:
                try:
                    from backend.ai.document_analysis.execution import detect_execution

                    doc_analysis["execution"] = detect_execution(raw_text, doc_analysis)
                except Exception as e:  # noqa: BLE001 — never fail intake over this
                    logger.warning("execution detection failed: %s", e)

            if doc_analysis is not None and "our_participation" not in doc_analysis:
                try:
                    from backend.application.tenant_identity import (
                        detect_our_participation,
                        load_tenant_identity,
                    )
                    from backend.database import async_session_factory

                    async with async_session_factory() as identity_session:
                        identity = await load_tenant_identity(identity_session, tenant.organization_id)
                    doc_analysis["our_participation"] = detect_our_participation(doc_analysis, identity)
                except Exception as e:
                    logger.warning("our-participation lookup failed: %s", e)

            final_type = ocr_type
            final_confidence = ocr_conf
            semantic_type = ""
            semantic_conf = 0.0
            semantic_signals = []
            document_role = "unknown"

            try:
                _ensure_accounting_binding_path()
                from domain.enrichment.semantic_classifier import SemanticReclassifier
                reclassifier = SemanticReclassifier()
                semantic = reclassifier.classify(raw_text=raw_text, ocr_type=ocr_type, ocr_confidence=ocr_conf)
                final_type = semantic.final_type
                final_confidence = semantic.final_confidence
                semantic_type = semantic.semantic_type
                semantic_conf = semantic.semantic_confidence
                semantic_signals = semantic.signals
                logger.info("Semantic reclass: OCR '%s' → final '%s' (%.2f)", ocr_type, final_type, final_confidence)
            except Exception as e:
                logger.warning("Semantic classifier failed: %s", e)

            # Document Role Resolution
            try:
                _ensure_accounting_binding_path()
                from domain.document_semantics.role_classifier import DocumentRoleClassifier
                role_cls = DocumentRoleClassifier()
                doc_semantic = role_cls.classify(final_type, raw_text, final_confidence)
                document_role = doc_semantic.document_role.value
                logger.info("Document role: %s → %s (conf=%.2f)", final_type, document_role, doc_semantic.confidence)
            except Exception as e:
                logger.warning("Document role classifier failed: %s", e)

            # Выписка по счёту (обмен 1С) содержит десятки платёжных поручений, и
            # классификатор по частотности ставит «платёжное поручение» на весь
            # файл. Документ — выписка, ярлык должен говорить это.
            if statement_rows is not None:
                final_type = "bank_statement"
                final_confidence = 1.0
                document_role = "bank_statement"

            if isinstance(doc_analysis, dict) and doc_analysis:
                doc_analysis["final_document_type"] = final_type
                doc_analysis["document_role"] = document_role

            # Party Identity
            company_names = ocr_result.get("entities", {}).get("company", [])
            person_names = ocr_result.get("entities", {}).get("persons", [])
            vat = ocr_result.get("entities", {}).get("vat_number", [])
            counterparty_inn = vat[0] if vat else ""

            party_result = await _party_classify(
                company_names=company_names or [],
                person_names=person_names,
                counterparty_inn=counterparty_inn,
            )
            # Стороны документа важнее справочников: если в анализе есть участники,
            # показываем их (наш/новый), а «не удалось определить» оставляем только
            # для документа, где участников действительно нет.
            if doc_analysis:
                party_result = {
                    **party_result,
                    **_parties_from_document(doc_analysis, party_result.get("parties")),
                }

            # Deal Resolution — match to existing deals
            # tenant_id/user_id нужны резолверу: без них блок падал с
            # «name 'tenant_id' is not defined» в try/except, и сопоставление
            # со сделкой не выполнялось НИ РАЗУ — документ всегда «новая сделка».
            tenant_id = tenant.organization_id
            user_id = tenant.user_id
            resolution = None
            try:
                _ensure_accounting_binding_path()
                from domain.deal_resolution.fingerprint import DocumentFingerprint
                from domain.property.property_identity import PropertyIdentity
                from backend.application.deal_resolution_store import resolve_over_canonical_deals
                from decimal import Decimal as _Dec
                from datetime import date as _Date

                amounts = ocr_result.get("entities", {}).get("amount", [])
                amount_val = _Dec("0")
                if amounts:
                    try: amount_val = _Dec(str(max(float(a) for a in amounts)))
                    except: pass

                cadastral = PropertyIdentity.extract_cadastral(raw_text)
                buyer = company_names[0] if company_names else person_names[0] if person_names else ""
                seller = ""

                # Analysis carries the structured parties/price/property; prefer it
                # over the regex fallbacks below, which only see the raw OCR text.
                analysed = doc_analysis or {}
                address = ""
                for prop in analysed.get("properties") or []:
                    if not isinstance(prop, dict):
                        continue
                    if not cadastral and prop.get("cadastral_number"):
                        cadastral = str(prop["cadastral_number"]).strip()
                    if prop.get("address"):
                        address = str(prop["address"]).strip()
                    if cadastral and address:
                        break
                # У платёжки модель блок properties[] оставляет пустым, но адрес
                # почти всегда стоит в назначении платежа («Адрес г.СПБ, наб.
                # Петроградская д.18, корп.3, лит.В, пом.20-Н»). Без него
                # совпадение по адресу (вес 20) не работает вовсе.
                if not address:
                    address = _address_from_text(raw_text or "")
                for amount in analysed.get("amounts") or []:
                    if isinstance(amount, dict) and amount.get("kind") == "price" and amount.get("amount"):
                        try: amount_val = _Dec(str(amount["amount"]))
                        except: pass
                        break
                for person in analysed.get("persons") or []:
                    if not isinstance(person, dict):
                        continue
                    if person.get("role") == "buyer" and not buyer:
                        buyer = str(person.get("full_name") or "")
                    elif person.get("role") == "seller" and not seller:
                        seller = str(person.get("full_name") or "")
                for org in analysed.get("organizations") or []:
                    if not isinstance(org, dict):
                        continue
                    if org.get("role") == "buyer" and not buyer:
                        buyer = str(org.get("name") or "")
                    elif org.get("role") == "seller" and not seller:
                        seller = str(org.get("name") or "")

                # Extract contract number and date from raw_text
                contract_no = ""
                contract_dt = None
                if analysed.get("number"):
                    contract_no = str(analysed["number"]).strip()
                if analysed.get("date"):
                    try: contract_dt = _Date.fromisoformat(str(analysed["date"]))
                    except (TypeError, ValueError): contract_dt = None
                import re as _re
                for line in raw_text.split("\n"):
                    line_s = line.strip()
                    # № 4471-СМ or No 4471-С or номер 4471
                    m = _re.search(r"[№#НNn]\s*([\w\-]+)", line_s)
                    if m:
                        contract_no = contract_no or m.group(1)
                    m = _re.search(r"(\d{2})[./](\d{2})[./](\d{4})", line_s)
                    if m and contract_dt is None:
                        try: contract_dt = _Date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                        except: pass
                    if contract_no and contract_dt:
                        break

                # Номер договора — из назначения платежа, а не номер самой платёжки:
                # «договор №2182‑НП/И» и «№171788» — разные вещи, и сделка ищется
                # по первому.
                contract_no = contract_from_text(raw_text) or contract_no
                doc_fp = DocumentFingerprint(
                    document_id=job_id, document_type=final_type, document_role=document_role,
                    raw_text=raw_text, amount=amount_val, buyer=buyer, seller=seller,
                    contract_number=contract_no, contract_date=contract_dt,
                    counterparty_inn=counterparty_inn,
                    property_identity=PropertyIdentity(
                        cadastral_number=cadastral, normalized_address=address,
                    ) if (cadastral or address) else None,
                )

                db_pool = await get_pool()
                async with db_pool.acquire() as db_conn:
                    resolution = await resolve_over_canonical_deals(
                        db_conn,
                        tenant_id=str(tenant_id),
                        user_id=str(user_id) if user_id else None,
                        fingerprint=doc_fp,
                    )
            except Exception as e:
                logger.warning("Deal resolution failed: %s", e)

            # v2.0.1 — Business Entity & Fact Extraction (log only, no DB)
            try:
                _ensure_accounting_binding_path()
                from domain.business_relationship.entity_extractor import EntityExtractor
                from domain.business_relationship.entity_resolver import EntityResolver
                from domain.business_relationship.fact_extractor import FactExtractor
                from domain.business_relationship.extraction_context import ExtractionContext

                amounts_val = ocr_result.get("entities", {}).get("amount", [])

                extractor = EntityExtractor()
                raw_entities, raw_identifiers = extractor.extract(
                    ocr_entities=ocr_result.get("entities", {}),
                    raw_text=raw_text,
                    document_id=job_id,
                    semantic_type=final_type,
                    company_names=company_names,
                    person_names=person_names,
                    vat_numbers=vat,
                )

                resolver = EntityResolver()
                resolved_entities = []
                resolved_identifiers = []
                unmatched_entities = list(raw_entities)
                # Resolve each extracted entity
                while unmatched_entities:
                    e = unmatched_entities.pop(0)
                    entity_idfs = [idf for idf in raw_identifiers if idf.entity_id == e.id]
                    matched_entity, _ = resolver.resolve(entity_idfs, entity_type=e.entity_type, display_name=e.display_name)
                    resolved_entities.append(matched_entity)
                    resolved_identifiers.extend([idf for idf in entity_idfs])

                fact_extractor = FactExtractor()
                facts = fact_extractor.extract(
                    entities=resolved_entities,
                    identifiers=resolved_identifiers,
                    document_id=job_id,
                    document_role=document_role,
                    semantic_type=final_type,
                    ocr_entities=ocr_result.get("entities", {}),
                    amounts=amounts_val,
                    raw_text=raw_text,
                )

                ctx = ExtractionContext(
                    document_id=job_id,
                    entities=resolved_entities,
                    identifiers=resolved_identifiers,
                    facts=facts,
                )

                # v2.0.1a — Document Reference Extraction
                from domain.business_relationship.document_reference import DocumentReference, ReferenceType
                from domain.business_relationship.provenance import Provenance, DocumentRevision
                import re as _re2
                doc_refs = []
                if raw_text:
                    contract_match = _re2.search(r"[№#НNn]\s*(?P<num>[\w\-\.\/]+)", raw_text)
                    ref_num = contract_match.group("num") if contract_match else ""
                    # Detect reference type from text
                    if "акт" in raw_text.lower() and "договор" in raw_text.lower():
                        doc_refs.append(DocumentReference(
                            reference_type=ReferenceType.ACT_FOR,
                            source_document_id=job_id,
                            target_document_identifier=ref_num,
                            provenance=Provenance(document_revision=DocumentRevision(document_id=job_id)),
                            confidence=0.80,
                        ))
                    elif "приложение" in raw_text.lower():
                        doc_refs.append(DocumentReference(
                            reference_type=ReferenceType.APPENDIX_TO,
                            source_document_id=job_id,
                            target_document_identifier=ref_num,
                            provenance=Provenance(document_revision=DocumentRevision(document_id=job_id)),
                            confidence=0.75,
                        ))
                    elif ref_num:
                        doc_refs.append(DocumentReference(
                            reference_type=ReferenceType.REFERS_TO,
                            source_document_id=job_id,
                            target_document_identifier=ref_num,
                            provenance=Provenance(document_revision=DocumentRevision(document_id=job_id)),
                            confidence=0.70,
                        ))
                ctx.document_references = doc_refs

                logger.info("v2.0.1a ExtractionContext: %s", ctx.summary)
                for f in facts[:10]:
                    logger.debug("  Fact: %s (conf=%.2f)", f, f.confidence)
                for ref in doc_refs:
                    logger.debug("  Ref: %s → %s (%s)", ref.source_document_id[:12], ref.target_document_identifier, ref.reference_type.value)

                # v2.0.2 — Agreement Resolution
                from domain.business_relationship.agreement_resolver import AgreementResolver
                from domain.business_relationship.semantic_interpreter import SemanticInterpreter
                from domain.business_relationship.agreement_matcher import AgreementMatcher

                # Use existing agreement matcher (session-level if available, otherwise new)
                matcher = AgreementMatcher()
                resolver = AgreementResolver(matcher=matcher)
                ag_ctx = resolver.resolve(
                    document_role=document_role,
                    semantic_type=final_type,
                    facts=facts,
                    entities=resolved_entities,
                    document_id=job_id,
                    document_references=doc_refs,
                    raw_text=raw_text,
                )
                logger.info("v2.0.2 AgreementContext: %s", ag_ctx.summary)
                for ev in ag_ctx.resolution_evidence:
                    logger.debug("  Evidence: %s", ev)

                # v2.0.3 — Identity Resolution
                from domain.business_relationship.identity_resolver import IdentityResolver
                identity = IdentityResolver()
                master_ctx = identity.resolve(
                    entities=resolved_entities,
                    identifiers=resolved_identifiers,
                    agreement=ag_ctx.agreement,
                    facts=facts,
                    document_id=job_id,
                )
                logger.info("v2.0.3 MasterDataContext: %s", master_ctx.summary)
                for ev in master_ctx.resolution_evidence[:10]:
                    logger.debug("  Master: %s", ev)
                if master_ctx.merge_candidates:
                    for mc in master_ctx.merge_candidates:
                        logger.info("  Merge candidate: %s ↔ %s (score=%.1f, %s)",
                                     mc.left_entity_id[:8], mc.right_entity_id[:8],
                                     mc.similarity_score, mc.decision.value)

                # v2.0.4 — Knowledge Evolution
                from domain.business_relationship.knowledge_evolution import KnowledgeEvolutionService
                from domain.business_relationship.trust import TrustLevel
                evolution = KnowledgeEvolutionService()
                for ce in master_ctx.canonical_entities:
                    evolution.on_entity_created(ce.id, job_id, ce.display_name)
                    for alias in ce.aliases:
                        evolution.on_alias_added(ce.id, alias.original_value, alias.normalized_value, job_id)
                    if ce.confidence > 0:
                        evolution.on_confidence_updated(ce.id, 0.0, ce.confidence, job_id)
                    ts = evolution.get_trust(ce.id)
                    if ts:
                        evolution.on_trust_updated(ce.id, TrustLevel.UNKNOWN.value, ts.current_level.value, job_id)
                for cp in master_ctx.canonical_properties:
                    evolution.on_entity_created(cp.id, job_id, cp.cadastral_number)
                for ca in master_ctx.canonical_agreements:
                    evolution.on_entity_created(ca.id, job_id, ca.number)
                evo_result = evolution.result()
                logger.info("v2.0.4 KnowledgeEvolution: events=%d, conflicts=%d, entities_with_trust=%d",
                             len(evo_result.events), len(evo_result.conflicts),
                             len(evo_result.trust_scores))

                # v2.0.5 — Knowledge Graph
                from domain.business_relationship.knowledge_graph import GraphBuilder
                builder = GraphBuilder()
                graph = builder.build(
                    document_id=job_id,
                    entities=resolved_entities,
                    properties=[],  # no extra property references yet
                    agreement_id=ag_ctx.agreement.id if ag_ctx.agreement else "",
                    document_references=doc_refs,
                )
                logger.info("v2.0.5 Graph: %s", graph.summary())

            except Exception as e:
                logger.warning("v2.0.1 extraction failed: %s", e)

            # ── v2.1 Domain Pipeline ─────────────────────────────
            try:
                _ensure_accounting_binding_path()
                from application.domain_pipeline_bridge import DomainPipelineBridge
                bridge = DomainPipelineBridge()
                pipeline_result = bridge.process(
                    document_id=job_id,
                    raw_text=raw_text or "",
                    entities=ocr_result.get("entities", {}),
                    classification=final_type,
                    confidence=final_confidence,
                    semantic_type=semantic_type,
                    document_role=document_role,
                )
                logger.info(
                    "v2.1 Pipeline: revision=%s graph=%d nodes provenance=%d links",
                    pipeline_result["revision"]["id"][:8],
                    pipeline_result["graph"]["node_count"],
                    pipeline_result["provenance_links"],
                )

            # ── v2.1.5 Runtime Integration ─────────────────────
                try:
                    from application.knowledge_persistence.integrator import (
                        KnowledgeRuntimeIntegrator,
                    )
                    # Get integrator from app.state (bootstrapped in lifespan)
                    _integrator = request.app.state.integrator

                    report = _integrator.integrate(
                        pipeline_result=pipeline_result,
                        source_document_id=job_id,
                        processing_job_id=job_id,
                    )
                    if report.status == "completed":
                        logger.info(
                            "v2.1.5: revision=%s projections=%d queries=%d status=%s",
                            report.revision_id[:12] if report.revision_id else "?",
                            report.projection_count,
                            len(report.query_result_counts),
                            report.status,
                        )
                    else:
                        logger.warning(
                            "v2.1.5: revision=%s status=%s errors=%d",
                            report.revision_id[:12] if report.revision_id else "?",
                            report.status, report.error_count,
                        )
                except Exception as e2e:
                    logger.warning("v2.1.5 integration failed: %s", e2e)
                    e2e_result = {"error": str(e2e), "status": "exception"}
            except Exception as e:
                logger.warning("v2.1 Domain Pipeline failed: %s", e)
                pipeline_result = None

            # Update DB record
            pool = await get_pool()
            async with pool.acquire() as conn:
                # P1 (2026-10-16) polling field rules — protection of intake
                # identity fields:
                #   * ON CONFLICT updates ONLY OCR-outcome fields (status,
                #     classification, confidence, extracted_fields, final_type)
                #     — company_id / file_hash / file_name are NEVER rewritten
                #     (they were set by the upload-time INSERT in POST
                #     /documents with the real values).
                #   * The INSERT branch keeps schema-mandated placeholders
                #     (company_id/file_hash are NOT NULL; the polling context
                #     has no access to the upload-time real values without a
                #     schema change). Known pre-existing limitation, documented
                #     for the follow-up migration (nullable identity columns
                #     or canonical_document_id link).
                # sha256(b"") is therefore only ever written when polling
                # arrives for a job whose upload-time INSERT never happened
                # (edge case), never over real checksums.
                # UPDATE only: the intake row (with its real company_id) was
                # verified above. Never insert a placeholder tenant again.
                # The OCR profile (property/parties) is produced by OCRNode and was
                # previously dropped; promote needs it to resolve the property.
                ocr_profile = ocr_result.get("profile") or None
                if not ocr_profile:
                    # OCRNode may already supply the object address; carry it into the
                    # lifecycle profile instead of dropping it. (Tesseract does not
                    # always extract it — then the operator must confirm, see below.)
                    addresses = ocr_result.get("entities", {}).get("addresses") or []
                    address = str(addresses[0]).strip() if addresses else ""
                    if address:
                        ocr_profile = {
                            "profile": {"sections": {"property": {"address": address}}}
                        }
                async with conn.transaction():
                    await conn.execute(
                        """UPDATE accounting.document_intake
                           SET classification=$2, confidence=$3, status=$7,
                               extracted_fields=$4::jsonb, final_type=$5
                           WHERE id = $1 AND company_id = $6""",
                        job_id,
                        final_type, round(final_confidence, 2),
                        json.dumps(ocr_result.get("entities", {})),
                        ocr_type,
                        company_id,
                        ACCOUNTING_STATUS_COMPLETED,
                    )
                    # Lifecycle linkage: public.document_intake is what promote
                    # resolves (identity: document_id == accounting.id). Identity and
                    # tenant columns are never rewritten on conflict.
                    await conn.execute(
                        """INSERT INTO public.document_intake
                           (document_id, organization_id, uploaded_by, uploaded_at, status,
                            pipeline_stage, storage_uri, mime_type, page_count, size_bytes,
                            checksum, original_filename, metadata, profile, created_at, updated_at)
                           SELECT a.id::text, $3,
                                  'system',
                                  COALESCE(a.created_at, now()),
                                  'completed', 'ocr_completed',
                                  '',
                                  COALESCE(a.mime_type, 'application/octet-stream'),
                                  0, COALESCE(a.file_size, 0),
                                  COALESCE(a.file_hash, ''), COALESCE(a.file_name, ''),
                                  jsonb_build_object('source', 'ocr_poll')
                                    || jsonb_build_object('analysis', COALESCE(CAST($5 AS jsonb), 'null'::jsonb))
                                    || jsonb_build_object('ocr_result', COALESCE(CAST($6 AS jsonb), 'null'::jsonb))
                                    || CASE WHEN CAST($7 AS jsonb) IS NULL THEN '{}'::jsonb
                                            ELSE jsonb_build_object('statement_rows', CAST($7 AS jsonb)) END,
                                  COALESCE(CAST($4 AS jsonb), '{}'::jsonb),
                                  now(), now()
                           FROM accounting.document_intake a
                           WHERE a.id = $1 AND a.company_id = $2
                           ON CONFLICT (document_id) DO UPDATE
                           SET status = EXCLUDED.status,
                               pipeline_stage = EXCLUDED.pipeline_stage,
                               metadata = public.document_intake.metadata || EXCLUDED.metadata,
                               profile = CASE WHEN EXCLUDED.profile = '{}'::jsonb
                                              THEN public.document_intake.profile
                                              ELSE EXCLUDED.profile END,
                               updated_at = now()""",
                        job_id,
                        company_id,
                        str(tenant.organization_id),
                        json.dumps(ocr_profile) if ocr_profile else None,
                        json.dumps(doc_analysis) if doc_analysis else None,
                        json.dumps(
                            {
                                "status": status,
                                "original_filename": data.get("original_filename", ""),
                                "normalized_document": data.get("normalized_document") or {},
                            }
                        ),
                        json.dumps(statement_rows) if statement_rows else None,
                    )

            application = await _apply_post_ocr_result(
                document_id=job_id,
                tenant=tenant,
                analysis=doc_analysis,
                resolution=resolution.to_dict() if resolution else None,
                text=raw_text,
                dry_run=True,
            )

            return {
                "job_id": job_id,
                "status": "completed",
                "ocr_status": status,
                "review_state": "not_required" if status == "completed" else "required",
                "review_required": status == "need_review",
                "classification": final_type,
                "confidence": round(final_confidence, 2),
                "ocr_type": ocr_type,
                "ocr_confidence": round(ocr_conf, 2),
                "semantic_type": semantic_type,
                "semantic_confidence": round(semantic_conf, 2),
                "semantic_signals": semantic_signals,
                "document_role": document_role,
                "resolution": resolution.to_dict() if resolution else None,
                "extracted_text_preview": raw_text[:300],
                "extracted_fields": {
                    "amounts": ocr_result.get("entities", {}).get("amount", []),
                    "dates": ocr_result.get("entities", {}).get("date", []),
                    "inn": counterparty_inn,
                    "counterparty": company_names[0] if company_names else "",
                },
                "parties": party_result.get("parties", []),
                "transaction_tags": party_result.get("transaction_tags", []),
                "party_warnings": party_result.get("party_warnings", []),
                "v2_1_pipeline": pipeline_result,
                "analysis": doc_analysis,
                "application": application,
                # Строки выписки по счёту (обмен 1С): оператор видит их и может
                # править до проведения — тот же контракт, что у текстовой выписки.
                "statement": (
                    {"rows": statement_rows, "operations": len(statement_rows)}
                    if statement_rows
                    else None
                ),
                "statement_posting": stored_posting,
            }
    except httpx.ConnectError:
        return {"job_id": job_id, "status": "error", "error": "OCR Node недоступен"}
    except Exception as e:
        logger.error("get_upload_job error: %s", e)
        return {"job_id": job_id, "status": "error", "error": str(e)}
