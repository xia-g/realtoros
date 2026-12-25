"""Минизадачи разбора операций и правило контура учёта (белая/серая).

Пайплайн: после проведения выписки, платёжного поручения или чека каждая
ранее не проведённая операция получает строку ``app.operation_review_tasks``:
что за операция, связана ли со сделкой, какой контур учёта.

Правило контура (ADR-060, две бухгалтерии):

* банк организации (``bank_statement``) — всегда белая бухгалтерия;
* платёжное поручение или чек от физлица — вопрос пользователю
  (``pending_question`` / ``contour_white_or_grey``);
* платёжное поручение от организации — белая бухгалтерия.

Белый контур попадает в налоговую отчётность, серый — только в аналитику.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

SOURCE_BANK_STATEMENT = "bank_statement"
SOURCE_PAYMENT_ORDER = "payment_order"
SOURCE_RECEIPT = "receipt"
SOURCE_MANUAL = "manual"

CONTOUR_WHITE = "white"
CONTOUR_GREY = "grey"
CONTOURS = frozenset({CONTOUR_WHITE, CONTOUR_GREY})

STATUS_NEEDS_REVIEW = "needs_review"
STATUS_PENDING_QUESTION = "pending_question"
STATUS_RESOLVED = "resolved"
STATUS_DISMISSED = "dismissed"

QUESTION_CONTOUR = "contour_white_or_grey"
QUESTION_LINK_DEAL = "link_deal"

QUESTION_CONTOUR_TEXT = (
    "Операция от физлица: укажите контур учёта — белая (для отчётности) "
    "или серая (только аналитика и закрытие комиссии)."
)
QUESTION_LINK_DEAL_TEXT = (
    "Поступление не привязано к сделке: привяжите операцию к существующей "
    "сделке или создайте новую."
)

_ORG_MARKER = re.compile(
    r"(?i)\b(ООО|ОАО|ЗАО|ПАО|АО|ИП|НКО|ГУП|МУП|ФГУП|ГКУ|ГБУ|МБУ|ФГБУ|АНО|ТСЖ|СНТ|ЖСК|ФОНД|LLC|LTD|INC|CORP)\b"
)


@dataclass(frozen=True)
class ContourDecision:
    contour: str | None
    source: str | None
    question_code: str | None
    question_text: str | None


def party_kind(party: str | None) -> str:
    """``organization`` | ``individual`` | ``unknown`` по названию стороны."""
    value = (party or "").strip()
    if not value:
        return "unknown"
    if _ORG_MARKER.search(value):
        return "organization"
    return "individual"


def decide_contour(
    source_type: str,
    *,
    payer: str | None = None,
    recipient: str | None = None,
) -> ContourDecision:
    """Правило контура учёта для операции."""
    if source_type == SOURCE_BANK_STATEMENT:
        return ContourDecision(CONTOUR_WHITE, "rule", None, None)
    if source_type == SOURCE_PAYMENT_ORDER:
        origin = payer or recipient
        if party_kind(origin) == "individual":
            return ContourDecision(None, None, QUESTION_CONTOUR, QUESTION_CONTOUR_TEXT)
        return ContourDecision(CONTOUR_WHITE, "rule", None, None)
    if source_type == SOURCE_RECEIPT:
        if party_kind(payer) == "individual":
            return ContourDecision(None, None, QUESTION_CONTOUR, QUESTION_CONTOUR_TEXT)
        return ContourDecision(CONTOUR_WHITE, "rule", None, None)
    return ContourDecision(None, None, QUESTION_CONTOUR, QUESTION_CONTOUR_TEXT)


def build_analysis(
    *,
    counterparty: str | None,
    direction: str | None,
    payment_type: str | None,
    deal_id: str | None,
    contract_number: str | None,
    contour_decision: ContourDecision,
) -> dict[str, Any]:
    """Детерминированный разбор операции (база для LLM-уточнения)."""
    kind = party_kind(counterparty)
    return {
        "operation_kind": payment_type or "unknown",
        "counterparty_kind": kind,
        "deal_related": bool(deal_id or contract_number),
        "needs_deal": direction == "in" and not deal_id,
        "contour_rule": (
            "organization_bank" if contour_decision.contour == CONTOUR_WHITE else "needs_user"
        ),
        "analyst": "rule",
    }


def _row_to_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(row)
    for key in ("task_id", "tenant_id", "deal_id", "created_by", "updated_by"):
        if data.get(key) is not None:
            data[key] = str(data[key])
    if data.get("amount") is not None:
        data["amount"] = float(data["amount"])
    if isinstance(data.get("operation_date"), date):
        data["operation_date"] = data["operation_date"].isoformat()
    for key in ("created_at", "updated_at"):
        if data.get(key) is not None:
            data[key] = data[key].isoformat()
    if data.get("analysis") is None:
        data["analysis"] = {}
    return data


def _resolve_status(
    *,
    contour: str | None,
    direction: str | None,
    deal_id: str | None,
) -> tuple[str, str | None, str | None]:
    if contour is None:
        return STATUS_PENDING_QUESTION, QUESTION_CONTOUR, QUESTION_CONTOUR_TEXT
    if direction == "in" and not deal_id:
        return STATUS_NEEDS_REVIEW, QUESTION_LINK_DEAL, QUESTION_LINK_DEAL_TEXT
    return STATUS_RESOLVED, None, None


class OperationReviewService:
    """Строки-обзоры операций: создание, список, ответ пользователя."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_operation(
        self,
        *,
        tenant_id: str | UUID,
        source_type: str,
        source_document_id: str,
        line_number: int = 1,
        operation_date: date | str | None = None,
        direction: str | None = None,
        amount: Any = None,
        counterparty: str | None = None,
        purpose: str | None = None,
        contract_number: str | None = None,
        payment_type: str | None = None,
        deal_id: str | UUID | None = None,
        payer: str | None = None,
        recipient: str | None = None,
        actor_id: str | UUID | None = None,
    ) -> dict[str, Any] | None:
        """Создаёт минизадачу для ранее не проведённой операции (идемпотентно)."""
        decision = decide_contour(source_type, payer=payer, recipient=recipient)
        origin = payer or recipient or counterparty
        status, question_code, question_text = _resolve_status(
            contour=decision.contour,
            direction=direction,
            deal_id=str(deal_id) if deal_id else None,
        )
        if status == STATUS_PENDING_QUESTION:
            question_code, question_text = decision.question_code, decision.question_text
        elif decision.question_code and decision.contour is None:
            question_code, question_text = decision.question_code, decision.question_text
        analysis = build_analysis(
            counterparty=origin,
            direction=direction,
            payment_type=payment_type,
            deal_id=str(deal_id) if deal_id else None,
            contract_number=contract_number,
            contour_decision=decision,
        )
        op_date = operation_date
        if isinstance(op_date, str) and op_date:
            try:
                op_date = date.fromisoformat(op_date[:10])
            except ValueError:
                op_date = None
        result = await self._session.execute(
            text(
                """
                INSERT INTO app.operation_review_tasks (
                    tenant_id, source_type, source_document_id, line_number,
                    operation_date, direction, amount, counterparty, purpose,
                    contract_number, payment_type, deal_id,
                    contour, contour_source, question_code, question_text,
                    status, analysis, created_by, updated_by
                ) VALUES (
                    CAST(:tenant_id AS uuid), :source_type, :source_document_id, :line_number,
                    :operation_date, :direction, :amount, :counterparty, :purpose,
                    :contract_number, :payment_type, CAST(:deal_id AS uuid),
                    :contour, :contour_source, :question_code, :question_text,
                    :status, CAST(:analysis AS jsonb), CAST(:actor_id AS uuid), CAST(:actor_id AS uuid)
                )
                ON CONFLICT (tenant_id, source_type, source_document_id, line_number)
                DO NOTHING
                RETURNING task_id::text AS task_id
                """
            ),
            {
                "tenant_id": str(tenant_id),
                "source_type": source_type,
                "source_document_id": str(source_document_id),
                "line_number": int(line_number),
                "operation_date": op_date,
                "direction": direction,
                "amount": amount,
                "counterparty": counterparty,
                "purpose": purpose,
                "contract_number": contract_number,
                "payment_type": payment_type,
                "deal_id": str(deal_id) if deal_id else None,
                "contour": decision.contour,
                "contour_source": decision.source,
                "question_code": question_code,
                "question_text": question_text,
                "status": status,
                "analysis": json.dumps(analysis, ensure_ascii=False),
                "actor_id": str(actor_id) if actor_id else None,
            },
        )
        created = result.first()
        if created is None:
            return None
        return await self.get_task(tenant_id=tenant_id, task_id=created[0])

    async def get_task(self, *, tenant_id: str | UUID, task_id: str) -> dict[str, Any] | None:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT * FROM app.operation_review_tasks
                     WHERE tenant_id = CAST(:tenant_id AS uuid)
                       AND task_id = CAST(:task_id AS uuid)
                    """
                ),
                {"tenant_id": str(tenant_id), "task_id": str(task_id)},
            )
        ).mappings().first()
        return _row_to_dict(row) if row else None

    async def list_tasks(
        self,
        *,
        tenant_id: str | UUID,
        status: str | None = None,
        contour: str | None = None,
        question_code: str | None = None,
        document_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["tenant_id = CAST(:tenant_id AS uuid)"]
        params: dict[str, Any] = {
            "tenant_id": str(tenant_id),
            "limit": max(1, min(int(limit), 500)),
            "offset": max(0, int(offset)),
        }
        if status:
            clauses.append("status = :status")
            params["status"] = status
        if contour:
            clauses.append("contour = :contour")
            params["contour"] = contour
        if question_code:
            clauses.append("question_code = :question_code")
            params["question_code"] = question_code
        if document_id:
            clauses.append("source_document_id = :document_id")
            params["document_id"] = document_id
        where = " AND ".join(clauses)
        total = (
            await self._session.execute(
                text(f"SELECT COUNT(*) FROM app.operation_review_tasks WHERE {where}"),
                params,
            )
        ).scalar_one()
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT * FROM app.operation_review_tasks
                     WHERE {where}
                     ORDER BY created_at DESC, line_number ASC
                     LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            )
        ).mappings().all()
        return {
            "items": [_row_to_dict(r) for r in rows],
            "total": int(total),
            "limit": params["limit"],
            "offset": params["offset"],
        }

    async def uncreated_deals(
        self,
        *,
        tenant_id: str | UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Поступления без сделки — операции, по которым сделка не создана."""
        params = {
            "tenant_id": str(tenant_id),
            "limit": max(1, min(int(limit), 500)),
            "offset": max(0, int(offset)),
        }
        where = (
            "tenant_id = CAST(:tenant_id AS uuid) AND direction = 'in' "
            "AND deal_id IS NULL AND status <> 'dismissed'"
        )
        total = (
            await self._session.execute(
                text(f"SELECT COUNT(*) FROM app.operation_review_tasks WHERE {where}"),
                params,
            )
        ).scalar_one()
        rows = (
            await self._session.execute(
                text(
                    f"""
                    SELECT * FROM app.operation_review_tasks
                     WHERE {where}
                     ORDER BY operation_date DESC NULLS LAST, created_at DESC
                     LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            )
        ).mappings().all()
        return {
            "items": [_row_to_dict(r) for r in rows],
            "total": int(total),
            "limit": params["limit"],
            "offset": params["offset"],
        }

    async def answer_task(
        self,
        *,
        tenant_id: str | UUID,
        task_id: str,
        contour: str | None = None,
        deal_id: str | None = None,
        status: str | None = None,
        actor_id: str | UUID | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        """Ответ пользователя: контур учёта, привязка к сделке или закрытие."""
        if contour is not None and contour not in CONTOURS:
            raise ValueError("contour must be 'white' or 'grey'")
        if status is not None and status not in {
            STATUS_NEEDS_REVIEW,
            STATUS_PENDING_QUESTION,
            STATUS_RESOLVED,
            STATUS_DISMISSED,
        }:
            raise ValueError("unknown status")
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT * FROM app.operation_review_tasks
                     WHERE tenant_id = CAST(:tenant_id AS uuid)
                       AND task_id = CAST(:task_id AS uuid)
                     FOR UPDATE
                    """
                ),
                {"tenant_id": str(tenant_id), "task_id": str(task_id)},
            )
        ).mappings().first()
        if row is None:
            return None
        current_deal_id = str(row["deal_id"]) if row["deal_id"] else None
        new_deal_id = str(deal_id) if deal_id else current_deal_id
        if deal_id:
            exists = (
                await self._session.execute(
                    text(
                        "SELECT 1 FROM app.deals WHERE tenant_id = CAST(:tenant_id AS uuid) "
                        "AND deal_id = CAST(:deal_id AS uuid) AND deleted_at IS NULL"
                    ),
                    {"tenant_id": str(tenant_id), "deal_id": str(deal_id)},
                )
            ).first()
            if exists is None:
                raise ValueError("deal not found")
        new_contour = contour if contour is not None else row["contour"]
        contour_source = "user" if contour is not None else row["contour_source"]

        if status == STATUS_DISMISSED:
            new_status, question_code, question_text = STATUS_DISMISSED, None, None
        elif status == STATUS_RESOLVED and contour is None and deal_id is None:
            new_status, question_code, question_text = STATUS_RESOLVED, None, None
        else:
            new_status, question_code, question_text = _resolve_status(
                contour=new_contour,
                direction=row["direction"],
                deal_id=new_deal_id,
            )
        analysis = dict(row["analysis"] or {})
        if note:
            analysis["user_note"] = note[:1000]
        updated = await self._session.execute(
            text(
                """
                UPDATE app.operation_review_tasks
                   SET contour = :contour,
                       contour_source = :contour_source,
                       deal_id = CAST(:deal_id AS uuid),
                       question_code = :question_code,
                       question_text = :question_text,
                       status = :status,
                       analysis = CAST(:analysis AS jsonb),
                       updated_by = CAST(:actor_id AS uuid),
                       updated_at = clock_timestamp()
                 WHERE tenant_id = CAST(:tenant_id AS uuid)
                   AND task_id = CAST(:task_id AS uuid)
                RETURNING *
                """
            ),
            {
                "tenant_id": str(tenant_id),
                "task_id": str(task_id),
                "contour": new_contour,
                "contour_source": contour_source,
                "deal_id": new_deal_id,
                "question_code": question_code,
                "question_text": question_text,
                "status": new_status,
                "analysis": json.dumps(analysis, ensure_ascii=False),
                "actor_id": str(actor_id) if actor_id else None,
            },
        )
        return _row_to_dict(updated.mappings().first())
