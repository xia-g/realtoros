"""Carry out the post-OCR application plan on the canonical model.

Pipeline position::

    upload → OCR → analysis → deal resolution → plan → **executor (this module)**

Writes go to the canonical tables only:

* create → ``app.deals`` through the domain ``DealApplicationService``
  (same primitives as ``POST /api/v1/deals``);
* attach → ``app.documents.deal_id`` through ``DocumentService.promote_to_deal``;
* the intake row is linked to its canonical document by
  ``canonical_document_bridge.ensure_canonical_document``.

A plan that does not write (review / dry run / off) returns without touching a
business row. Every call is idempotent: a document already attached to a deal
reports ``already_applied``, and a repeated create reuses the deal with the same
number.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import date as _date
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.document_analysis.application import ApplyAction, plan_application
from backend.core.property_attributes import PROPERTY_ATTRIBUTES, clean_attributes
from backend.ai.document_analysis.execution import detect_execution
from backend.application.canonical_document_bridge import ensure_canonical_document
from backend.application.deal_parties import (
    extract_parties,
    persist_deal_parties,
    persist_extracted_data,
)
from backend.application.deal_tax_obligations import apply_deal_taxes
from backend.application.document_obligations import (
    CALENDAR_KEY,
    OBLIGATIONS_KEY,
    REMINDER_KEY,
    TAXES_AUTO_POST_KEY,
    TAX_REMINDER_KEY,
    mark_execution_outcome,
    retire_completed_entries,
    write_document_entries,
)
from backend.application.document_service import DocumentService
from backend.application.tenant_identity import (
    TenantIdentity,
    detect_our_participation,
    load_tenant_identity,
)
from backend.core.settings import get_setting
from backend.domains.deal.application.deal_service import (
    DealApplicationService as DealService,
)
from backend.domains.deal.models import Deal
from backend.platform.database.postgres_repository import create_repository
from backend.platform.database.postgres_uow import PostgresUnitOfWork
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_sqlalchemy_session,
)
from backend.platform.session.context import TenantContext as PlatformTenantContext

logger = logging.getLogger(__name__)

MODE_KEY = "ai.post_ocr.apply.mode"
MIN_CONFIDENCE_KEY = "ai.post_ocr.apply.min_confidence"
ATTACH_MIN_SCORE_KEY = "ai.post_ocr.apply.attach_min_score"
AUTO_CREATE_KEY = "ai.post_ocr.apply.auto_create_deal"
AUTO_ATTACH_KEY = "ai.post_ocr.apply.auto_attach_deal"

_STATE_SQL = text(
    """
    SELECT dl.deal_id::text AS deal_id, dl.deal_number
      FROM accounting.document_intake i
      LEFT JOIN app.documents d ON d.document_id = i.canonical_document_id
      LEFT JOIN app.deals dl ON dl.deal_id = d.deal_id AND dl.deleted_at IS NULL
     WHERE i.id = CAST(:document_id AS uuid)
    """
)

_DEAL_BY_NUMBER_SQL = text(
    """
    SELECT deal_id::text AS deal_id, deal_number, deal_stage::text AS deal_stage
      FROM app.deals
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND deal_number = :deal_number
       AND deleted_at IS NULL
    """
)

_PROPERTY_SQL = text(
    """
    SELECT property_id::text
      FROM app.properties
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND cadastral_number = :cadastral
       AND deleted_at IS NULL
     LIMIT 1
    """
)

_PROPERTY_BY_ADDRESS_SQL = text(
    """
    SELECT property_id::text
      FROM app.properties
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND address_raw = :address
       AND deleted_at IS NULL
     LIMIT 1
    """
)

_INSERT_PROPERTY_SQL = text(
    """
    INSERT INTO app.properties (
        property_id, tenant_id, property_type, status, cadastral_number,
        address_raw, address_parsed, total_area, floor, build_year,
        created_by, updated_by
    ) VALUES (
        gen_random_uuid(), CAST(:tenant_id AS uuid), :property_type, 'DRAFT',
        :cadastral_number, :address_raw, '{}'::jsonb, :total_area, :floor,
        :build_year, CAST(:user_id AS uuid), CAST(:user_id AS uuid)
    )
    RETURNING property_id::text
    """
)

#: Документы, которые не создают сделку, а уточняют карточку объекта.
#: Выписка ЕГРН описывает сам объект и зарегистрированные права; сделки в ней нет.
_PROPERTY_EXTRACT_TYPES = ("egrn", "egrn_extract")
_PROPERTY_EXTRACT_INTENTS = ("update_property",)


def _is_property_extract(analysis: Mapping[str, Any]) -> bool:
    """True, если документ — выписка/справка об объекте, а не сделка."""
    doc_type = str(analysis.get("document_type") or "").strip().lower()
    if doc_type in _PROPERTY_EXTRACT_TYPES:
        return True
    routing = analysis.get("routing") or {}
    return str(routing.get("intent") or "").strip().lower() in _PROPERTY_EXTRACT_INTENTS


#: Обновление карточки объекта тем, что сказано в документе.
#: `COALESCE(:x, column)` — незаполненное в документе поле остаётся как было.
_UPDATE_PROPERTY_SQL = text(
    """
    UPDATE app.properties
       SET total_area = COALESCE(:total_area, total_area),
           floor = COALESCE(:floor, floor),
           property_type = COALESCE(:property_type, property_type),
           address_raw = COALESCE(:address, address_raw),
           updated_at = now(),
           updated_by = CAST(:user_id AS uuid)
     WHERE property_id = CAST(:property_id AS uuid)
    """
)

#: Правообладатель из выписки. Повтор не вставляем: у одного объекта один владелец.
_INSERT_RIGHT_SQL = text(
    """
    INSERT INTO app.property_rights (
        right_id, property_id, tenant_id, owner_name,
        share_numerator, share_denominator, registration_number, registration_date
    )
    SELECT gen_random_uuid(), CAST(:property_id AS uuid), CAST(:tenant_id AS uuid),
           CAST(:owner_name AS varchar),
           COALESCE(CAST(:share_numerator AS integer), 1),
           COALESCE(CAST(:share_denominator AS integer), 1),
           COALESCE(CAST(:registration_number AS varchar), ''),
           CAST(:registration_date AS date)
     WHERE NOT EXISTS (
        SELECT 1 FROM app.property_rights
         WHERE property_id = CAST(:property_id AS uuid)
           AND lower(owner_name) = lower(CAST(:owner_name AS text))
     )
    """
)

#: Характеристики объекта ложатся в jsonb-мешок (миграция 123). До её применения
#: колонки нет — тогда значения уходят в отчёт, а не теряются.
_MERGE_ATTRIBUTES_SQL = text(
    """
    UPDATE app.properties
       SET attributes = COALESCE(attributes, '{}'::jsonb) || CAST(:attributes AS jsonb),
           updated_at = now(),
           updated_by = CAST(:user_id AS uuid)
     WHERE property_id = CAST(:property_id AS uuid)
    """
)

_ATTRIBUTES_COLUMN_SQL = text(
    """
    SELECT 1
      FROM information_schema.columns
     WHERE table_schema = 'app' AND table_name = 'properties' AND column_name = 'attributes'
    """
)

#: Текущее состояние карточки — что показать оператору до/после.
_PROPERTY_STATE_SQL = text(
    """
    SELECT property_type, total_area, floor, address_raw
      FROM app.properties
     WHERE property_id = CAST(:property_id AS uuid)
    """
)

#: Analysis ``property_type`` / ``purpose`` vocabulary → ``app.properties.property_type``.
#:
#: Сопоставление по границам слов, а не по подстрокам: «нежилое помещение» содержит
#: «жилое помещение», и подстрочный поиск записывал нежилой объект как квартиру.
#: «Помещение» без уточнения — последнее правило, после жилого.
_PROPERTY_TYPE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PARKING", re.compile(r"машино[\s-]?мест\w*|паркинг\w*|парковочн\w*|гараж\w*")),
    # Дом раньше участка: «жилой дом с участком» — это дом, а не земля.
    ("HOUSE", re.compile(r"жилой\s+дом\w*|\bдом\w*|коттедж\w*|\bижс\b")),
    ("LAND", re.compile(r"земельн\w*|\bземл[яеи]\b|\bучаст\w*|\bижс\b")),
    ("ROOM", re.compile(r"\bкомнат\w*")),
    ("APARTMENT", re.compile(r"\bквартир\w*|апартамент\w*|\bжил\w+\s+помещени\w*")),
    ("COMMERCIAL", re.compile(
        r"нежил\w*|офис\w*|склад\w*|торгов\w*|коммерческ\w*|производственн\w*|\bпомещени\w*"
    )),
)


@dataclass(frozen=True)
class ApplyPolicy:
    """Effective ``ai.post_ocr.apply.*`` settings for one application run."""

    mode: str = "apply"
    min_confidence: float = 0.85
    attach_min_score: float = 95.0
    #: Operator switches: when off, the plan is returned as review and the panel
    #: asks the user before a deal is created or a document attached.
    auto_create: bool = False
    auto_attach: bool = False
    #: Calendar switches: obligations of the contract and its key dates become
    #: ``public.obligations`` entries; ``reminder_days`` is their lead time.
    obligations_auto_create: bool = False
    calendar_auto_create: bool = False
    reminder_days: int = 3
    #: Tax switches: УСН/НДС of the deal become obligations and ledger entries;
    #: ``tax_reminder_days`` is their lead time before the payment due date.
    taxes_auto_post: bool = True
    tax_reminder_days: int = 7

    @classmethod
    async def load(
        cls,
        session: AsyncSession,
        *,
        tenant_id: Any = None,
        use_cache: bool = True,
    ) -> "ApplyPolicy":
        return cls(
            mode=str(
                await get_setting(session, MODE_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            min_confidence=_as_float(
                await get_setting(
                    session, MIN_CONFIDENCE_KEY, tenant_id=tenant_id, use_cache=use_cache
                )
            ),
            attach_min_score=_as_float(
                await get_setting(
                    session, ATTACH_MIN_SCORE_KEY, tenant_id=tenant_id, use_cache=use_cache
                )
            ),
            auto_create=bool(
                await get_setting(session, AUTO_CREATE_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            auto_attach=bool(
                await get_setting(session, AUTO_ATTACH_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            obligations_auto_create=bool(
                await get_setting(session, OBLIGATIONS_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            calendar_auto_create=bool(
                await get_setting(session, CALENDAR_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            reminder_days=_reminder_days(
                await get_setting(session, REMINDER_KEY, tenant_id=tenant_id, use_cache=use_cache)
            ),
            taxes_auto_post=bool(
                await get_setting(
                    session, TAXES_AUTO_POST_KEY, tenant_id=tenant_id, use_cache=use_cache
                )
            ),
            tax_reminder_days=_reminder_days(
                await get_setting(
                    session, TAX_REMINDER_KEY, tenant_id=tenant_id, use_cache=use_cache
                )
            ),
        )


class PostOcrApplyService:
    """Turn an analysis result into a canonical deal write, guarded by the planner."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def apply(
        self,
        *,
        document_id: str,
        tenant_id: str | UUID,
        user_id: str | UUID | None,
        analysis: Mapping[str, Any] | None,
        resolution: Mapping[str, Any] | None,
        policy: ApplyPolicy,
        property_id: str | None = None,
        transaction_price: Any = None,
        deal_number: str | None = None,
        as_draft: bool = False,
    ) -> dict[str, Any]:
        analysis = dict(analysis or {})
        await self._bind(tenant_id, user_id)

        # Выписка ЕГРН описывает объект и права, а не сделку: её применение —
        # обновление карточки объекта, а не создание сделки. Договор в выписке
        # упоминается только как основание права, поэтому ветка идёт первой.
        if _is_property_extract(analysis):
            if policy.mode != "apply" or not user_id:
                return {
                    "plan": {
                        "action": "update_property",
                        "mode": policy.mode,
                        "document_type": analysis.get("document_type"),
                        "reasons": ["apply_disabled" if policy.mode != "apply" else "no_user"],
                    },
                    "proposed_action": "update_property",
                    "applied": False,
                    "status": "review",
                    "deal_id": None,
                    "deal_number": None,
                    "deal_stage": None,
                    "error": None,
                }
            attach_deal_id = None
            if (resolution or {}).get("decision") == "auto_attach":
                attach_deal_id = str((resolution or {}).get("matched_deal_id") or "") or None
            return await self._apply_property_extract(
                tenant_id=tenant_id,
                user_id=user_id,
                analysis=analysis,
                document_id=document_id,
                deal_id=attach_deal_id,
            )

        price = _as_decimal(transaction_price if transaction_price is not None else _price_from(analysis))
        property_id = property_id or await self._property_from_analysis(tenant_id, analysis)

        decision = plan_application(
            analysis,
            resolution,
            mode=policy.mode,
            min_confidence=policy.min_confidence,
            attach_min_score=policy.attach_min_score,
            property_id=property_id,
            transaction_price=price,
        )
        # The document names an object the tenant has not registered yet. A DRAFT
        # property is recorded from the document itself, then the plan is re-run;
        # this happens only on the creating path, never for an attach.
        if (
            property_id is None
            and decision.action is ApplyAction.REVIEW
            and "property_unresolved" in decision.reasons
        ):
            property_id = await self._property_from_analysis(
                tenant_id, analysis, user_id=user_id, create=True
            )
            if property_id:
                decision = plan_application(
                    analysis,
                    resolution,
                    mode=policy.mode,
                    min_confidence=policy.min_confidence,
                    attach_min_score=policy.attach_min_score,
                    property_id=property_id,
                    transaction_price=price,
                )
        # The plan is what the pipeline *could* do; the flags decide whether it may
        # do it without a human. With them off the document stays in review and the
        # panel offers the action to the user.
        proposed_action = decision.action.value
        if decision.action is ApplyAction.CREATE_DEAL and not policy.auto_create:
            decision = replace(decision, action=ApplyAction.REVIEW, reasons=("auto_create_disabled",))
        elif decision.action is ApplyAction.ATTACH_TO_DEAL and not policy.auto_attach:
            decision = replace(decision, action=ApplyAction.REVIEW, reasons=("auto_attach_disabled",))

        result: dict[str, Any] = {
            "plan": decision.to_dict(),
            "proposed_action": proposed_action,
            "applied": False,
            "status": _status_for_non_write(policy.mode, decision.action.value),
            "deal_id": None,
            "deal_number": None,
            "deal_stage": None,
            "error": None,
        }

        state = (
            await self._session.execute(_STATE_SQL, {"document_id": str(document_id)})
        ).mappings().first()
        if state and state["deal_id"]:
            result.update(status="already_applied", deal_id=state["deal_id"], deal_number=state["deal_number"])
            return result
        if not decision.writes:
            return result

        canonical_document_id = await ensure_canonical_document(
            self._session,
            tenant_id=tenant_id,
            user_id=user_id,
            document_id=document_id,
            document_type=str(analysis.get("document_type") or "") or None,
            title=str(analysis.get("title") or "") or None,
        )
        if not canonical_document_id or not user_id:
            result["status"] = "review"
            result["plan"]["reasons"] = list(result["plan"]["reasons"]) + ["document_not_stored"]
            return result

        try:
            if decision.action.value == "create_deal":
                deal_id, number, actual_stage = await self._create_deal(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    property_id=str(property_id),
                    price=price,
                    deal_number=deal_number or str(analysis.get("number") or "") or _auto_number(document_id),
                    draft=as_draft,
                )
                # The unit of work committed; its transaction-local binding is gone.
                await self._bind(tenant_id, user_id)
                await DocumentService(self._session).promote_to_deal(
                    tenant_id=UUID(str(tenant_id)),
                    user_id=UUID(str(user_id)),
                    document_id=canonical_document_id,
                    deal_id=deal_id,
                )
                result.update(
                    status="created", deal_id=deal_id, deal_number=number,
                    deal_stage=actual_stage,
                )
            else:
                deal_id = str(decision.deal_id)
                await DocumentService(self._session).promote_to_deal(
                    tenant_id=UUID(str(tenant_id)),
                    user_id=UUID(str(user_id)),
                    document_id=canonical_document_id,
                    deal_id=deal_id,
                )
                result.update(status="attached", deal_id=deal_id)
            await self._session.execute(
                text(
                    "UPDATE accounting.document_intake SET promoted_deal_id = CAST(:deal AS uuid) "
                    "WHERE id = CAST(:document_id AS uuid)"
                ),
                {"deal": result["deal_id"], "document_id": str(document_id)},
            )
            result["applied"] = True

            # Everything the document says, not only the deal link: persons and
            # organisations become clients/counterparties, the sided ones become
            # deal parties, the whole payload is kept on the extracted-data record.
            # Our own organisation and staff are never clients: they are matched
            # against the tenant identity and linked as our participants.
            try:
                parties = extract_parties(analysis)
                identity = await self._load_identity(tenant_id)
                await self._ensure_execution(document_id, analysis, identity)
                result["our_participation"] = analysis.get("our_participation") or detect_our_participation(analysis, identity)
                cadastral = ""
                for prop in analysis.get("properties") or []:
                    if isinstance(prop, dict) and prop.get("cadastral_number"):
                        cadastral = str(prop["cadastral_number"]).strip()
                        break
                try:
                    async with self._session.begin_nested():
                        await persist_extracted_data(
                            self._session,
                            tenant_id=str(tenant_id),
                            user_id=str(user_id),
                            document_id=canonical_document_id,
                            analysis=analysis,
                            parties=parties,
                            cadastral_number=cadastral,
                            transaction_price=price if price else None,
                            contract_date=analysis.get("date") or None,
                        )
                except Exception as exc:  # noqa: BLE001 — the extraction log must not block parties
                    logger.warning("extracted-data write failed for %s: %s", document_id, exc)
                async with self._session.begin_nested():
                    result["parties"] = await persist_deal_parties(
                        self._session,
                        tenant_id=str(tenant_id),
                        user_id=str(user_id),
                        deal_id=str(result["deal_id"]),
                        parties=parties,
                        identity=identity,
                    )
                # Подписанный акт означает, что объект уже перешёл: отражаем это на
                # самом объекте, чтобы он не висел DRAFT после сделки.
                # Привязка транзакции сбрасывается коммитом promote_to_deal, а
                # RLS-политика без неё не видит ни сделки, ни объекта.
                await self._bind(tenant_id, user_id)
                prop = next(
                    (p for p in analysis.get("properties") or [] if isinstance(p, dict)),
                    {},
                )
                try:
                    async with self._session.begin_nested():
                        outcome = await mark_execution_outcome(
                            self._session,
                            deal_id=str(result["deal_id"]),
                            analysis=analysis,
                            property_type=_property_type(prop),
                            total_area=_positive_decimal(prop.get("area_sqm")),
                        )
                    if outcome:
                        result.update(outcome)
                except Exception as exc:  # noqa: BLE001 — статус объекта не должен ронять сделку
                    logger.warning("execution outcome failed for %s: %s", document_id, exc)
                # Записи, созданные по договору до подписания, стали фактом:
                # снимаем их, иначе «Передача объекта по акту» висит в календаре
                # уже принятой сделки.
                try:
                    async with self._session.begin_nested():
                        retired = await retire_completed_entries(
                            self._session,
                            deal_id=str(result["deal_id"]),
                            document_id=str(canonical_document_id),
                            execution=analysis.get("execution"),
                        )
                    if retired.get("removed"):
                        result["retired_entries"] = retired
                except Exception as exc:  # noqa: BLE001 — ретрай не должен ронять сделку
                    logger.warning("entry retirement failed for %s: %s", document_id, exc)

                if policy.obligations_auto_create or policy.calendar_auto_create:
                    async with self._session.begin_nested():
                        result["calendar"] = await write_document_entries(
                            self._session,
                            tenant_id=str(tenant_id),
                            document_id=str(canonical_document_id),
                            deal_id=str(result["deal_id"]),
                            analysis=analysis,
                            organization=identity.primary_organization,
                            reminder_days=policy.reminder_days,
                            with_obligations=policy.obligations_auto_create,
                            with_calendar=policy.calendar_auto_create,
                        )

                # Налоги сделки: УСН по ставке из налогового профиля и НДС
                # платежами в бюджет — в обязательства, с проводкой в
                # бухгалтерии. Не хватает данных — задача «догрузите документ».
                if policy.taxes_auto_post:
                    try:
                        async with self._session.begin_nested():
                            result["taxes"] = await apply_deal_taxes(
                                self._session,
                                tenant_id=str(tenant_id),
                                user_id=user_id,
                                deal_id=str(result["deal_id"]),
                                document_id=str(canonical_document_id),
                                organization_id=(identity.primary_organization or {}).get("id"),
                                analysis=analysis,
                                participation=result.get("our_participation"),
                                price=price,
                                reminder_days=policy.tax_reminder_days,
                            )
                    except Exception as exc:  # noqa: BLE001 — налоги не должны отменять сделку
                        logger.warning("deal tax accrual failed for %s: %s", document_id, exc)
            except Exception as exc:  # noqa: BLE001 — the deal is written; parties must not undo it
                logger.warning("party persistence failed for %s: %s", document_id, exc)
                await self._session.rollback()
                await self._bind(tenant_id, user_id)
                result["parties_error"] = f"{type(exc).__name__}: {exc}"

            await self._log_deal_event(
                tenant_id=tenant_id,
                deal_id=result.get("deal_id"),
                user_id=user_id,
                event_type="DOCUMENT_APPLIED",
                title=_applied_title(analysis, result),
                description=_applied_summary(result),
                metadata={
                    "document_id": str(document_id),
                    "deal_id": result.get("deal_id"),
                    "status": result.get("status"),
                    "deal_stage": result.get("deal_stage"),
                    "property_status": result.get("property_status"),
                    "calendar": result.get("calendar"),
                    "retired_entries": result.get("retired_entries"),
                    "taxes": result.get("taxes"),
                    "parties": result.get("parties"),
                },
            )
        except Exception as exc:  # noqa: BLE001 — the caller must still answer the poll
            logger.warning("post-OCR application failed for %s: %s", document_id, exc)
            await self._session.rollback()
            result["status"] = "failed"
            result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    async def _load_identity(self, tenant_id: str | UUID) -> TenantIdentity:
        """Tenant organisations and staff; a broken lookup never blocks a deal."""
        try:
            return await load_tenant_identity(self._session, tenant_id)
        except Exception as exc:  # noqa: BLE001 — identity is an enrichment
            logger.warning("tenant identity lookup failed: %s", exc)
            return TenantIdentity()

    async def _ensure_execution(
        self, document_id: str, analysis: dict[str, Any], identity: TenantIdentity
    ) -> None:
        """Fill the execution block for analyses stored before signature detection.

        The poll path computes it on read; an analysis persisted by an older build
        has no ``execution``, so the apply would create duties the papers already
        executed and would leave the object DRAFT.
        """
        if not analysis.get("our_participation"):
            analysis["our_participation"] = detect_our_participation(analysis, identity)
        if analysis.get("execution"):
            return
        try:
            async with self._session.begin_nested():
                value = (
                    await self._session.execute(
                        text(
                            "SELECT extracted_text FROM accounting.document_intake "
                            "WHERE id = CAST(:document_id AS uuid)"
                        ),
                        {"document_id": str(document_id)},
                    )
                ).scalar()
        except Exception as exc:  # noqa: BLE001 — the text is an enrichment
            logger.warning("intake text lookup failed for %s: %s", document_id, exc)
            return
        raw = str(value or "")
        if not raw.strip():
            return
        analysis["execution"] = detect_execution(raw, analysis)

    async def _bind(self, tenant_id: str | UUID, user_id: str | UUID | None) -> None:
        """(Re)bind tenant + user: the binding is transaction-local and commits clear it."""
        if not user_id:
            return
        await bind_sqlalchemy_session(
            self._session,
            ActorContext(
                tenant_id=tenant_id,
                user_id=UUID(str(user_id)),
                actor_type="USER",
            ),
        )

    async def _log_deal_event(
        self,
        *,
        tenant_id: str | UUID,
        deal_id: str | None,
        user_id: str | UUID | None,
        event_type: str,
        title: str,
        description: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        """Записать событие в журнал сделки (``app.deal_timeline_events``).

        Журнал показывает оператору, что именно сделал загруженный документ:
        какие свойства объекта изменились, сколько прав добавлено, что
        начислено. Ошибка записи не отменяет применение документа.
        """
        if not deal_id:
            return
        try:
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.deal_timeline_events (
                        id, tenant_id, deal_id, event_type, source_component,
                        actor_id, title, description, metadata
                    ) VALUES (
                        CAST(:id AS uuid), CAST(:tenant_id AS uuid), CAST(:deal_id AS uuid),
                        :event_type, 'post_ocr_apply', CAST(:actor AS uuid),
                        :title, :description, CAST(:meta AS jsonb)
                    )
                    """
                ),
                {
                    "id": str(uuid4()),
                    "tenant_id": str(tenant_id),
                    "deal_id": str(deal_id),
                    "event_type": event_type,
                    "actor": str(user_id) if user_id else None,
                    "title": title[:255],
                    "description": description or None,
                    "meta": json.dumps(dict(metadata or {}), ensure_ascii=False, default=str),
                },
            )
        except Exception as exc:  # noqa: BLE001 — журнал не должен отменять применение
            logger.warning("deal timeline event failed for %s: %s", deal_id, exc)

    async def _create_deal(
        self,
        *,
        tenant_id: str | UUID,
        user_id: str | UUID,
        property_id: str,
        price: Decimal,
        deal_number: str,
        draft: bool = False,
    ) -> tuple[str, str, str]:
        existing = (
            await self._session.execute(
                _DEAL_BY_NUMBER_SQL,
                {"tenant_id": str(tenant_id), "deal_number": deal_number},
            )
        ).mappings().first()
        if existing:
            stage = str(existing.get("deal_stage") or ("DRAFT" if draft else "INITIATION"))
            if not draft and stage == "DRAFT":
                # A draft deal created before the signature was confirmed must not
                # stay a draft once the operator confirms the signed document.
                row = (
                    await self._session.execute(
                        text(
                            """
                            UPDATE app.deals
                               SET deal_stage = 'INITIATION', updated_at = now(),
                                   updated_by = CAST(:user AS uuid), version = version + 1
                             WHERE deal_id = CAST(:deal_id AS uuid)
                               AND deal_stage = 'DRAFT'
                            RETURNING deal_stage::text AS deal_stage
                            """
                        ),
                        {"deal_id": str(existing["deal_id"]), "user": str(user_id)},
                    )
                ).mappings().first()
                if row:
                    stage = str(row["deal_stage"])
            return str(existing["deal_id"]), str(existing["deal_number"]), stage

        if draft:
            # Unsigned document: the deal is a draft (migration 114), it keeps the
            # property and the price but no lifecycle event is claimed.
            deal_id = str(uuid4())
            await self._session.execute(
                text(
                    """
                    INSERT INTO app.deals (
                        deal_id, tenant_id, deal_number, deal_stage, property_id,
                        lead_agent_id, transaction_price, deposit_amount, version,
                        created_by, updated_by
                    ) VALUES (
                        CAST(:deal_id AS uuid), CAST(:tenant_id AS uuid), :number, 'DRAFT',
                        CAST(:property_id AS uuid), CAST(:user AS uuid), :price, :deposit, 1,
                        CAST(:user AS uuid), CAST(:user AS uuid)
                    )
                    ON CONFLICT (tenant_id, deal_number) WHERE deleted_at IS NULL DO NOTHING
                    """
                ),
                {
                    "deal_id": deal_id,
                    "tenant_id": str(tenant_id),
                    "number": deal_number[:64],
                    "property_id": str(property_id),
                    "price": price,
                    "deposit": Decimal("0"),
                    "user": str(user_id),
                },
            )
            row = (
                await self._session.execute(
                    _DEAL_BY_NUMBER_SQL,
                    {"tenant_id": str(tenant_id), "deal_number": deal_number},
                )
            ).mappings().first()
            if row:
                return str(row["deal_id"]), str(row["deal_number"]), str(row.get("deal_stage") or "DRAFT")
            return deal_id, deal_number, "DRAFT"

        tenant_uuid = UUID(str(tenant_id))
        user_uuid = UUID(str(user_id))
        ctx = PlatformTenantContext(tenant_id=tenant_uuid, user_id=user_uuid, actor_type="USER")
        repo = create_repository(self._session, Deal, actor_id=user_uuid)
        try:
            async with PostgresUnitOfWork.from_session(
                self._session, tenant_id=tenant_uuid, user_id=user_uuid, actor_type="USER"
            ) as uow:
                deal = await DealService(repo, uow).create_deal(
                    ctx,
                    deal_number=deal_number,
                    transaction_price=price,
                    property_id=UUID(str(property_id)),
                )
            return (
                str(deal.id),
                deal.deal_number,
                str(getattr(deal, "deal_stage", None) or ("DRAFT" if draft else "INITIATION")),
            )
        except IntegrityError:
            # Concurrent retry created the same business key: reuse it.
            existing = (
                await self._session.execute(
                    _DEAL_BY_NUMBER_SQL,
                    {"tenant_id": str(tenant_id), "deal_number": deal_number},
                )
            ).mappings().first()
            if existing:
                return (
                    str(existing["deal_id"]),
                    str(existing["deal_number"]),
                    str(existing.get("deal_stage") or "INITIATION"),
                )
            raise

    async def _intake_text(self, document_id: str | UUID) -> str:
        row = (
            await self._session.execute(_INTAKE_TEXT_SQL, {"document_id": str(document_id)})
        ).first()
        return str(row[0] or "") if row else ""

    async def _apply_property_extract(
        self,
        *,
        tenant_id: str | UUID,
        user_id: str | UUID,
        analysis: Mapping[str, Any],
        document_id: str | UUID,
        deal_id: str | UUID | None = None,
    ) -> dict[str, Any]:
        """Применить выписку/справку об объекте: карточка + зарегистрированные права.

        Берём максимум того, что документ действительно утверждает: кадастровый
        номер и адрес (ими объект и находится), тип, площадь, этаж, дату
        регистрации права, правообладателей. Чего в карточке нет (кадастровая
        стоимость, обременения) — возвращаем в отчёте, а не теряем.
        """
        prop = next(
            (item for item in analysis.get("properties") or [] if isinstance(item, Mapping)),
            None,
        )
        result: dict[str, Any] = {
            "plan": {
                "action": "update_property",
                "mode": "apply",
                "document_type": analysis.get("document_type"),
                "reasons": [],
            },
            "proposed_action": "update_property",
            "applied": False,
            "status": "review",
            "deal_id": None,
            "deal_number": None,
            "deal_stage": None,
            "error": None,
            "property_id": None,
            "property_updates": {},
            "rights_added": 0,
            "extracted": {},
            "warnings": [],
        }
        if not prop:
            result["error"] = "PROPERTY_NOT_DESCRIBED"
            result["warnings"] = ["В документе не описан объект недвижимости"]
            return result

        property_id = await self._property_from_analysis(
            tenant_id, analysis, user_id=user_id, create=True
        )
        if not property_id:
            result["error"] = "PROPERTY_UNRESOLVED"
            result["warnings"] = ["Не удалось определить объект: нет кадастрового номера и адреса"]
            return result
        result["property_id"] = property_id

        before = (
            await self._session.execute(_PROPERTY_STATE_SQL, {"property_id": property_id})
        ).mappings().first() or {}

        area = _positive_decimal(prop.get("area_sqm"))
        floor = _as_int(prop.get("floor"))
        mapped_type = _property_type(prop)
        # Адрес из OCR содержит опечатки («литера. В»), поэтому заполняем только
        # пустое поле, а расхождение показываем оператору вместо перезаписи.
        address = str(prop.get("address") or "").strip() or None
        current_address = str(before.get("address_raw") or "").strip()
        if current_address:
            if address and _address_key(address) != _address_key(current_address):
                result["warnings"].append(
                    f"Адрес в документе отличается от карточки: «{address}» — оставлен адрес карточки"
                )
            address = None

        await self._session.execute(
            _UPDATE_PROPERTY_SQL,
            {
                "property_id": property_id,
                "user_id": str(user_id),
                "total_area": area,
                "floor": floor,
                "property_type": None if mapped_type == "UNKNOWN" else mapped_type,
                "address": address,
            },
        )
        after = (
            await self._session.execute(_PROPERTY_STATE_SQL, {"property_id": property_id})
        ).mappings().first() or {}
        result["property_updates"] = {
            field: {"from": _jsonable(before.get(field)), "to": _jsonable(after.get(field))}
            for field in ("property_type", "total_area", "floor", "address_raw")
            if _jsonable(before.get(field)) != _jsonable(after.get(field))
        }

        # Права: только те, кого документ называет правообладателем. Получатель
        # выписки и представитель собственника в права не попадают.
        # Дату регистрации берём из key_dates, а если модель положила её в
        # характеристики объекта — оттуда: без даты право не записать.
        registration_date = _as_date(
            (analysis.get("key_dates") or {}).get("registration_date")
            or (prop.get("attributes") or {}).get("right_registration_date")
        )
        share_numerator, share_denominator = _parse_share(prop.get("share"))
        raw_text = await self._intake_text(document_id)
        candidates: list[str] = []
        for person in analysis.get("persons") or []:
            name = str(person.get("full_name") or "").strip()
            if name:
                candidates.append(name)
        for organization in analysis.get("organizations") or []:
            name = str(organization.get("name") or "").strip()
            if name:
                candidates.append(name)
        owners = _rightsholders(raw_text, candidates)
        if candidates and not owners:
            result["warnings"].append(
                "В документе не найден раздел «Правообладатель» — правообладатели "
                "показаны в отчёте, но в права не записаны"
            )
            result["extracted"]["owners_unconfirmed"] = candidates

        existing = {
            str(row[0]).lower()
            for row in (
                await self._session.execute(
                    text(
                        "SELECT owner_name FROM app.property_rights "
                        "WHERE property_id = CAST(:property_id AS uuid)"
                    ),
                    {"property_id": property_id},
                )
            ).all()
        }
        added = 0
        if owners and not registration_date:
            result["warnings"].append(
                "Дата государственной регистрации права в документе не найдена — "
                "правообладатели показаны в отчёте, но в права не записаны"
            )
            result["extracted"]["owners"] = owners
        for name in (dict.fromkeys(owners) if registration_date else ()):
            if name.lower() in existing:
                continue
            await self._session.execute(
                _INSERT_RIGHT_SQL,
                {
                    "property_id": property_id,
                    "tenant_id": str(tenant_id),
                    "owner_name": name[:255],
                    "share_numerator": share_numerator,
                    "share_denominator": share_denominator,
                    "registration_number": str(
                        (analysis.get("key_dates") or {}).get("registration_number") or ""
                    ),
                    "registration_date": registration_date,
                },
            )
            existing.add(name.lower())
            added += 1
        result["rights_added"] = added

        # Характеристики, которым не нужна отдельная колонка.
        attributes: dict[str, object] = dict(clean_attributes(prop.get("attributes")))
        cadastral_value = next(
            (
                amount.get("amount")
                for amount in analysis.get("amounts") or []
                if str(amount.get("kind") or "") == "cadastral_value"
            ),
            None,
        )
        if cadastral_value is not None:
            attributes.setdefault("cadastral_value", str(cadastral_value))
        if prop.get("purpose"):
            attributes.setdefault("purpose", str(prop["purpose"]))
        if prop.get("share"):
            attributes.setdefault("share", str(prop["share"]))
        if prop.get("floors_total"):
            attributes.setdefault("floors_total", prop["floors_total"])
        if prop.get("build_year"):
            attributes.setdefault("build_year", prop["build_year"])
        encumbrances = [str(item) for item in prop.get("encumbrances") or [] if str(item)]
        if encumbrances:
            attributes.setdefault("encumbrances", encumbrances)
        if registration_date:
            attributes.setdefault("right_registration_date", registration_date.isoformat())

        column_present = (
            await self._session.execute(_ATTRIBUTES_COLUMN_SQL)
        ).first() is not None
        if attributes and column_present:
            await self._session.execute(
                _MERGE_ATTRIBUTES_SQL,
                {
                    "property_id": property_id,
                    "user_id": str(user_id),
                    "attributes": json.dumps(attributes, ensure_ascii=False),
                },
            )
            result["attributes_saved"] = sorted(attributes)
            unknown = [key for key in attributes if key not in PROPERTY_ATTRIBUTES]
            if unknown:
                result["warnings"].append(
                    "Характеристики без описания в реестре: " + ", ".join(sorted(unknown))
                )
        elif attributes:
            # Миграция 123 ещё не применена — не теряем данные, отдаём в отчёт.
            result["extracted"].update(attributes)
            result["warnings"].append(
                "Колонки app.properties.attributes ещё нет (миграция 123) — "
                "характеристики показаны в отчёте применения"
            )

        if deal_id:
            try:
                canonical_document_id = await ensure_canonical_document(
                    self._session,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    document_id=str(document_id),
                    document_type=str(analysis.get("document_type") or "") or None,
                    title=str(analysis.get("title") or "") or None,
                )
                if canonical_document_id:
                    await DocumentService(self._session).promote_to_deal(
                        tenant_id=UUID(str(tenant_id)),
                        user_id=UUID(str(user_id)),
                        document_id=canonical_document_id,
                        deal_id=str(deal_id),
                    )
                    await self._session.execute(
                        text(
                            "UPDATE accounting.document_intake SET promoted_deal_id = CAST(:deal AS uuid) "
                            "WHERE id = CAST(:document_id AS uuid)"
                        ),
                        {"deal": str(deal_id), "document_id": str(document_id)},
                    )
                    head = (
                        await self._session.execute(
                            text(
                                "SELECT deal_number, deal_stage::text AS deal_stage "
                                "FROM app.deals WHERE deal_id = CAST(:deal AS uuid)"
                            ),
                            {"deal": str(deal_id)},
                        )
                    ).mappings().first()
                    result.update(
                        deal_id=str(deal_id),
                        deal_number=(head or {}).get("deal_number"),
                        deal_stage=(head or {}).get("deal_stage"),
                        document_attached=True,
                    )
                else:
                    result["warnings"].append(
                        "Документ не прикреплён к сделке: у загрузки нет сохранённого файла"
                    )
            except Exception as exc:  # noqa: BLE001 — карточка уже обновлена, привязку показываем предупреждением
                logger.warning("property extract attach failed for %s: %s", document_id, exc)
                result["warnings"].append(f"Документ не прикреплён к сделке: {exc}")

        result.update(applied=True, status="property_updated")
        await self._log_deal_event(
            tenant_id=tenant_id,
            deal_id=result.get("deal_id"),
            user_id=user_id,
            event_type="PROPERTY_UPDATED",
            title="Объект обновлён по документу: "
            + str(
                analysis.get("title")
                or analysis.get("document_type")
                or document_id
            ),
            description=_property_extract_summary(result),
            metadata={
                "document_id": str(document_id),
                "property_id": result.get("property_id"),
                "property_updates": result.get("property_updates") or {},
                "rights_added": result.get("rights_added") or 0,
                "attributes_saved": result.get("attributes_saved") or [],
                "warnings": result.get("warnings") or [],
            },
        )
        return result

    async def _property_from_analysis(
        self,
        tenant_id: str | UUID,
        analysis: Mapping[str, Any],
        *,
        user_id: str | UUID | None = None,
        create: bool = False,
    ) -> str | None:
        """Resolve the document's property by cadastral number or address.

        With ``create=True`` a DRAFT candidate is recorded when the tenant has not
        registered the object yet; the candidate carries only what the document
        states and never invents values. The default is read-only, so the attach
        path writes nothing.
        """
        for prop in analysis.get("properties") or []:
            if not isinstance(prop, dict):
                continue
            cadastral = str(prop.get("cadastral_number") or "").strip()
            address = str(prop.get("address") or "").strip()
            if cadastral:
                row = (
                    await self._session.execute(
                        _PROPERTY_SQL, {"tenant_id": str(tenant_id), "cadastral": cadastral}
                    )
                ).first()
                if row:
                    return str(row[0])
            if address:
                row = (
                    await self._session.execute(
                        _PROPERTY_BY_ADDRESS_SQL, {"tenant_id": str(tenant_id), "address": address}
                    )
                ).first()
                if row:
                    return str(row[0])
            if not create or not (cadastral or address):
                continue
            return await self._create_property(
                tenant_id=tenant_id,
                user_id=user_id,
                prop=prop,
                cadastral=cadastral or None,
                address=address or None,
            )
        return None

    async def _create_property(
        self,
        *,
        tenant_id: str | UUID,
        user_id: str | UUID | None,
        prop: Mapping[str, Any],
        cadastral: str | None,
        address: str | None,
    ) -> str | None:
        params = {
            "tenant_id": str(tenant_id),
            "user_id": str(user_id) if user_id else None,
            "property_type": _property_type(prop),
            "cadastral_number": cadastral,
            "address_raw": address,
            "total_area": _positive_decimal(prop.get("area_sqm")),
            "floor": _as_int(prop.get("floor")),
            "build_year": _as_int(prop.get("build_year") or prop.get("year_built")),
        }
        for attempt in range(2):
            try:
                async with self._session.begin_nested():
                    row = (await self._session.execute(_INSERT_PROPERTY_SQL, params)).first()
                if row:
                    return str(row[0])
            except IntegrityError:
                # Concurrent insert of the same cadastral number: reuse it.
                if not cadastral:
                    raise
                row = (
                    await self._session.execute(
                        _PROPERTY_SQL, {"tenant_id": str(tenant_id), "cadastral": cadastral}
                    )
                ).first()
                if row:
                    return str(row[0])
                if attempt:
                    raise
        return None


def _property_type(prop: Mapping[str, Any]) -> str:
    """Map the document's type vocabulary onto ``app.properties.property_type``."""
    raw = " ".join(
        str(prop.get(key) or "").strip().lower()
        for key in ("property_type", "purpose", "category")
    ).strip()
    raw = raw.replace("ё", "е")
    for code, pattern in _PROPERTY_TYPE_RULES:
        if pattern.search(raw):
            return code
    return "UNKNOWN"


_INTAKE_TEXT_SQL = text(
    """
    SELECT COALESCE(
        metadata->'ocr_result'->'normalized_document'->>'raw_text', ''
    ) AS raw_text
      FROM public.document_intake
     WHERE document_id::text = :document_id
    """
)

#: Слова, которые вводят зону правообладателя в выписке.
_RIGHTSHOLDER_LABEL = re.compile(r"правообладател\w*\s*:", re.IGNORECASE)


def _rightsholders(raw_text: str, candidates: list[str]) -> list[str]:
    """Кого документ называет правообладателем.

    В выписке рядом стоят «Получатель выписки» и «(представитель правообладателя)»,
    и они не собственники. Поэтому берём только имена, встречающиеся в зоне после
    метки «Правообладатель:», и сравниваем по основе фамилии/названия — в тексте
    они стоят в косвенном падеже («Шульгиной Ирины Юрьевны»).
    """
    text = " ".join((raw_text or "").split())
    if not text or not candidates:
        return []
    labels = list(_RIGHTSHOLDER_LABEL.finditer(text))
    if not labels:
        return []
    zones = " ".join(text[m.end() : m.end() + 400] for m in labels).lower()
    owners: list[str] = []
    for name in candidates:
        # Основа фамилии/названия: в выписке они стоят в косвенном падеже
        # («Шульгиной»), поэтому сравниваем по первым 6 символам.
        stem = name.split()[0][:6].lower() if name.split() else ""
        if len(stem) >= 5 and stem in zones:
            owners.append(name)
    return owners


def _address_key(value: str) -> str:
    """Сравнение адресов без регистра, пунктуации и лишних пробелов."""
    return " ".join(re.sub(r"[^\w\s]", " ", str(value or "").lower()).split())


def _parse_share(value: Any) -> tuple[int | None, int | None]:
    """«1/2» из выписки → (1, 2). Пусто → доли по умолчанию (целый объект)."""
    raw = str(value or "").strip()
    if "/" not in raw:
        return None, None
    numerator, _, denominator = raw.partition("/")
    try:
        num, den = int(numerator.strip()), int(denominator.strip())
    except ValueError:
        return None, None
    if num <= 0 or den <= 0:
        return None, None
    return num, den


def _as_date(value: Any) -> _date | None:
    """Строка «2026-07-02» → date: asyncpg ждёт date, а не str."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return _date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _jsonable(value: Any) -> Any:
    """Значение из БД в JSON-пригодный вид (для отчёта «было → стало»)."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _positive_decimal(value: Any) -> Decimal | None:
    number = _as_decimal(value)
    return number if number > 0 else None


def _as_int(value: Any) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _reminder_days(value: Any) -> int:
    """Setting value → 0..30 days; 0 is a valid lead time (announce on the day)."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 3
    return max(0, min(30, number))


def _price_from(analysis: Mapping[str, Any]) -> Any:
    amounts = analysis.get("amounts") or []
    for item in amounts:
        if str((item or {}).get("kind") or "").lower() == "price":
            return item.get("amount")
    return max((_as_decimal((i or {}).get("amount")) for i in amounts), default=Decimal("0"))


def _auto_number(document_id: str) -> str:
    return f"AUTO-{str(document_id).replace('-', '')[:12].upper()}"


def _as_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _status_for_non_write(mode: str, action: str) -> str:
    if action == "skip":
        return "skipped"
    if mode == "dry_run":
        return "dry_run"
    return "review"


_PROPERTY_FIELD_LABELS: dict[str, str] = {
    "property_type": "тип объекта",
    "total_area": "площадь, м²",
    "floor": "этаж",
    "address_raw": "адрес",
}


def _property_extract_summary(result: Mapping[str, Any]) -> str:
    """Что изменила выписка в карточке объекта и правах — одной строкой."""
    parts: list[str] = []
    updates = result.get("property_updates")
    if isinstance(updates, Mapping) and updates:
        changes = ", ".join(
            f"{_PROPERTY_FIELD_LABELS.get(field, field)}: "
            f"{change.get('from') or '—'} → {change.get('to') or '—'}"
            for field, change in updates.items()
            if isinstance(change, Mapping)
        )
        if changes:
            parts.append(changes)
    rights = int(result.get("rights_added") or 0)
    if rights:
        parts.append(f"добавлено правообладателей: {rights}")
    attrs = result.get("attributes_saved") or []
    if attrs:
        parts.append("характеристики: " + ", ".join(str(a) for a in attrs))
    warnings = [str(w) for w in (result.get("warnings") or []) if str(w)]
    if warnings:
        parts.append("; ".join(warnings))
    return " · ".join(parts)


def _applied_title(analysis: Mapping[str, Any], result: Mapping[str, Any]) -> str:
    doc = str(
        analysis.get("title")
        or analysis.get("number")
        or analysis.get("document_type")
        or "документ"
    )
    if result.get("status") == "created":
        return f"Сделка создана по документу: {doc}"
    return f"Документ добавлен в сделку: {doc}"


def _applied_summary(result: Mapping[str, Any]) -> str:
    parts: list[str] = []
    if result.get("deal_stage"):
        parts.append(f"стадия сделки: {result['deal_stage']}")
    if result.get("property_status"):
        parts.append(f"статус объекта: {result['property_status']}")
    parties = result.get("parties")
    if isinstance(parties, Mapping):
        linked = parties.get("deal_parties") or []
        if linked:
            parts.append(f"сторон в сделке: {len(linked)}")
        created = int(parties.get("clients_created") or 0) + int(
            parties.get("counterparties_created") or 0
        )
        if created:
            parts.append(f"заведено новых: {created}")
    calendar = result.get("calendar")
    if isinstance(calendar, Mapping) and calendar.get("created"):
        parts.append(f"записей в календаре: {calendar['created']}")
    retired = result.get("retired_entries")
    if isinstance(retired, Mapping) and retired.get("removed"):
        parts.append(f"снято устаревших записей: {retired['removed']}")
    taxes = result.get("taxes")
    if isinstance(taxes, Mapping):
        charges = taxes.get("charges")
        if isinstance(charges, list) and charges:
            parts.append(f"начислено налогов: {len(charges)}")
        if taxes.get("task_id"):
            parts.append("создана задача по налогам")
    return " · ".join(parts)
