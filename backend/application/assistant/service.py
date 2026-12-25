"""AssistantService — ответы помощника по данным бухгалтерского контура.

Поток:
  1. собрать факты (сделки, платежи, комиссии, объекты, клиенты, документы,
     минизадачи разбора операций) через read-only выборки тенанта;
  2. если по сущностям ничего не найдено и вопрос не общий — вернуть
     «данных не найдено» без вызова модели;
  3. вызвать внутреннюю LLM через ``backend.ai.router.route(TaskType.CHAT)``
     (провайдер/модель/лимиты — из настроек панели ``ai.business.*``);
  4. при недоступности LLM вернуть детерминированную сводку по фактам;
  5. записать трассировку (вопрос, факты, источники, ответ, статус LLM)
     в ``app.ai_call_log``.
"""

from __future__ import annotations

import json
import time
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.router import TaskType, route
from backend.application.assistant.data import AssistantDataService, query_tokens
from backend.application.assistant.prompts import (
    ASSISTANT_PROMPT_VERSION,
    ASSISTANT_SYSTEM_PROMPT,
)

_GENERAL_KEYWORDS = (
    "комисс",
    "сводк",
    "итог",
    "всего",
    "сколько",
    "недостающ",
    "не создан",
    "несоздан",
    "контур",
    "операц",
    "белая",
    "серая",
    "проводк",
    "налог",
    "отчёт",
    "отчет",
    "баланс",
    "все сделк",
    "сделок",
    "открыт",
)


def _has_general_intent(question: str) -> bool:
    lowered = (question or "").lower()
    return any(word in lowered for word in _GENERAL_KEYWORDS)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


class AssistantService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: str | UUID,
        organization_id: str | None = None,
        user_id: str | UUID | None = None,
    ) -> None:
        self._session = session
        self._tenant_id = str(tenant_id)
        self._user_id = str(user_id) if user_id else None
        self._data = AssistantDataService(
            session, tenant_id=tenant_id, organization_id=organization_id
        )

    async def ask(
        self,
        question: str,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise ValueError("question is required")
        correlation_id = uuid4().hex[:16]
        facts, sources, entity_hit = await self._collect_facts(question, date_from, date_to)
        llm_meta: dict[str, Any] = {
            "status": "skipped",
            "provider": None,
            "model": None,
            "latency_ms": 0,
            "error": None,
        }
        if not entity_hit and not _has_general_intent(question):
            answer = (
                "Данных по запросу не найдено. Уточните номер сделки, адрес объекта, "
                "имя клиента или название документа — либо добавьте нужный документ."
            )
            await self._trace(correlation_id, question, facts, sources, answer, llm_meta)
            return {
                "answer": answer,
                "sources": sources,
                "data": facts,
                "llm": llm_meta,
                "correlation_id": correlation_id,
            }

        prompt = self._build_prompt(question, facts)
        started = time.perf_counter()
        try:
            response = await route(
                TaskType.CHAT,
                prompt,
                system_prompt=ASSISTANT_SYSTEM_PROMPT,
                correlation_id=correlation_id,
                user_id=self._user_id,
            )
        except Exception as exc:  # noqa: BLE001 — помощник не должен падать без LLM
            response = None
            llm_meta = {
                "status": "error",
                "provider": None,
                "model": None,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "error": f"{type(exc).__name__}: {exc}",
            }
        if response is not None:
            llm_meta = {
                "status": "ok" if response.status == "success" else "error",
                "provider": response.provider,
                "model": response.model_name,
                "latency_ms": response.latency_ms
                if response.latency_ms
                else int((time.perf_counter() - started) * 1000),
                "error": response.error_message,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "cost_usd": response.cost_usd,
            }
            if response.status == "success" and response.content.strip():
                answer = response.content.strip()
            else:
                answer = self._fallback_answer(question, facts, llm_meta.get("error"))
                llm_meta["status"] = "error"
        else:
            answer = self._fallback_answer(question, facts, llm_meta.get("error"))

        await self._trace(correlation_id, question, facts, sources, answer, llm_meta)
        return {
            "answer": answer,
            "sources": sources,
            "data": facts,
            "llm": llm_meta,
            "correlation_id": correlation_id,
        }

    async def _collect_facts(
        self,
        question: str,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        facts: dict[str, Any] = {}
        sources: list[dict[str, Any]] = []
        seen_sources: set[tuple[str, str]] = set()

        def add_source(kind: str, item_id: Any, title: Any) -> None:
            if item_id is None:
                return
            key = (kind, str(item_id))
            if key in seen_sources:
                return
            seen_sources.add(key)
            sources.append({"type": kind, "id": str(item_id), "title": str(title or "")})

        deal_matches = await self._data.find_deals(question)
        cards = []
        for deal in deal_matches:
            card = await self._data.deal_card(str(deal["deal_id"]))
            if card:
                cards.append(card)
                add_source("deal", deal["deal_id"], f"Сделка {deal.get('deal_number')}")
                for doc in card.get("documents", []):
                    add_source(
                        "document",
                        doc.get("document_id"),
                        doc.get("title") or doc.get("document_type"),
                    )
        if cards:
            facts["deals"] = cards

        properties = await self._data.find_properties(question)
        if properties:
            facts["properties"] = properties
            for item in properties:
                add_source("property", item.get("property_id"), item.get("address_raw"))

        clients = await self._data.find_clients(question)
        if clients:
            facts["clients"] = clients
            for item in clients:
                add_source(
                    "client",
                    item.get("client_id"),
                    " ".join(
                        str(item.get(k) or "")
                        for k in ("last_name", "first_name")
                    ).strip(),
                )

        documents = await self._data.find_documents(question)
        if documents:
            facts["documents"] = documents
            for item in documents:
                add_source("document", item.get("document_id"), item.get("original_filename"))

        reviewed = await self._data.review_overview()
        facts["operation_review"] = reviewed
        for item in reviewed.get("pending_questions", []) + reviewed.get("needs_review", []):
            add_source("operation_review", item.get("task_id"), item.get("purpose"))
        for item in reviewed.get("uncreated_deals", []):
            add_source("operation_review", item.get("task_id"), item.get("purpose"))

        lower = question.lower()
        is_commission_question = "комисс" in lower or "commission" in lower
        if is_commission_question or _has_general_intent(question):
            facts["commission_summary"] = await self._data.commissions_summary(
                date_from=_parse_date(date_from), date_to=_parse_date(date_to)
            )
            facts["overview"] = await self._data.overview()

        warnings = []
        for payment in facts.get("commission_summary", {}).get("top_deals", []):
            add_source("deal", payment.get("deal_number"), f"Сделка {payment.get('deal_number')}")

        entity_hit = bool(deal_matches or properties or clients or documents)
        return facts, sources, entity_hit

    def _build_prompt(self, question: str, facts: dict[str, Any]) -> str:
        payload = json.dumps(facts, ensure_ascii=False, default=str)
        if len(payload) > 30000:
            payload = payload[:30000] + "\n... (данные усечены по лимиту контекста)"
        return (
            f"Версия промпта: {ASSISTANT_PROMPT_VERSION}\n"
            f"ВОПРОС ПОЛЬЗОВАТЕЛЯ:\n{question}\n\n"
            f"ДАННЫЕ (JSON, только чтение):\n{payload}\n\n"
            "Ответь на вопрос пользователя строго по этим данным и укажи источники."
        )

    def _fallback_answer(
        self,
        question: str,
        facts: dict[str, Any],
        error: str | None = None,
    ) -> str:
        lines: list[str] = []
        for card in facts.get("deals", [])[:3]:
            deal = card.get("deal", {})
            lines.append(
                f"Сделка {deal.get('deal_number')}: стадия {deal.get('deal_stage')}, "
                f"цена {deal.get('transaction_price')}, ожидаемая комиссия "
                f"{deal.get('commission_expected')}, согласованная комиссия "
                f"{deal.get('commission_agreed')}, начислено комиссии "
                f"{card.get('commission_income_allocated')}; "
                f"платежей {len(card.get('payments', []))}, документов "
                f"{len(card.get('documents', []))}, не хватает документов "
                f"{len(card.get('missing_documents', []))}."
            )
        if facts.get("properties"):
            for prop in facts["properties"][:3]:
                lines.append(
                    f"Объект {prop.get('property_id')}: {prop.get('address_raw')}, "
                    f"тип {prop.get('property_type')}, статус {prop.get('status')}, "
                    f"площадь {prop.get('total_area')}, кадастр {prop.get('cadastral_number')}."
                )
        if facts.get("clients"):
            for client in facts["clients"][:3]:
                lines.append(
                    f"Клиент {client.get('last_name')} {client.get('first_name')}: "
                    f"телефон {client.get('phone')}, статус {client.get('qualification_status')}."
                )
        if facts.get("documents"):
            for doc in facts["documents"][:3]:
                lines.append(
                    f"Документ {doc.get('original_filename')} (id {doc.get('document_id')}): "
                    f"статус {doc.get('status')}."
                )
        summary = facts.get("commission_summary", {})
        if summary:
            totals = summary.get("totals", {})
            lines.append(
                f"Комиссии: всего {totals.get('commission_total', 0)} "
                f"по {totals.get('commission_allocations', 0)} начислениям."
            )
            for row in summary.get("top_deals", [])[:5]:
                lines.append(
                    f"  сделка {row.get('deal_number')}: {row.get('commission')}"
                )
        review = facts.get("operation_review", {})
        if review:
            lines.append(
                f"Операции: ждут ответа пользователя {review.get('pending_question_count', 0)}, "
                f"требуют разбора {review.get('needs_review_count', 0)}, "
                f"поступлений без сделки {review.get('uncreated_deals_count', 0)}."
            )
        if not lines:
            lines.append("Данных по запросу не найдено. Уточните запрос или добавьте документы.")
        if error:
            lines.append(f"(LLM недоступна: {error}; ответ собран по данным карточек.)")
        return "\n".join(lines)

    async def _trace(
        self,
        correlation_id: str,
        question: str,
        facts: dict[str, Any],
        sources: list[dict[str, Any]],
        answer: str,
        llm_meta: dict[str, Any],
    ) -> None:
        metadata = {
            "prompt_version": ASSISTANT_PROMPT_VERSION,
            "question": question[:2000],
            "sources": sources[:50],
            "tool_calls": _tool_calls(facts),
            "answer": answer[:4000],
            "prompt_chars": len(json.dumps(facts, ensure_ascii=False, default=str)),
        }
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    text(
                        """
                        INSERT INTO app.ai_call_log (
                            correlation_id, user_id, tenant_id, provider, model_name,
                            task_type, prompt_tokens, completion_tokens, total_tokens,
                            cost_usd, latency_ms, status, error_message, metadata
                        ) VALUES (
                            :correlation_id, CAST(:user_id AS uuid), CAST(:tenant_id AS uuid),
                            :provider, :model_name, 'assistant_chat',
                            :prompt_tokens, :completion_tokens, :total_tokens,
                            :cost_usd, :latency_ms, :status, :error_message,
                            CAST(:metadata AS jsonb)
                        )
                        """
                    ),
                    {
                        "correlation_id": correlation_id,
                        "user_id": self._user_id,
                        "tenant_id": self._tenant_id,
                        "provider": str(llm_meta.get("provider") or "none")[:50],
                        "model_name": str(llm_meta.get("model") or "none")[:100],
                        "prompt_tokens": int(llm_meta.get("prompt_tokens") or 0),
                        "completion_tokens": int(llm_meta.get("completion_tokens") or 0),
                        "total_tokens": int(llm_meta.get("prompt_tokens") or 0)
                        + int(llm_meta.get("completion_tokens") or 0),
                        "cost_usd": float(llm_meta.get("cost_usd") or 0),
                        "latency_ms": int(llm_meta.get("latency_ms") or 0),
                        "status": str(llm_meta.get("status") or "skipped")[:20],
                        "error_message": (llm_meta.get("error") or None),
                        "metadata": json.dumps(metadata, ensure_ascii=False, default=str),
                    },
                )
        except Exception:  # noqa: BLE001 — трассировка не должна ломать ответ
            pass


def _tool_calls(facts: dict[str, Any]) -> list[dict[str, Any]]:
    calls = []
    if "deals" in facts:
        calls.append({"tool": "deal_card", "count": len(facts["deals"])})
    if "properties" in facts:
        calls.append({"tool": "find_properties", "count": len(facts["properties"])})
    if "clients" in facts:
        calls.append({"tool": "find_clients", "count": len(facts["clients"])})
    if "documents" in facts:
        calls.append({"tool": "find_documents", "count": len(facts["documents"])})
    if "commission_summary" in facts:
        calls.append({"tool": "commissions_summary", "count": 1})
    if "operation_review" in facts:
        calls.append({"tool": "review_overview", "count": 1})
    if "overview" in facts:
        calls.append({"tool": "overview", "count": 1})
    return calls
