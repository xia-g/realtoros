"""Помощник: сбор контекста, контракт вызова LLM, fallback и «не найдено».

Модель подменяется только здесь (unit-тест), вне тестов ответы не подделываются.
"""

from __future__ import annotations

import json

import pytest

from backend.ai.providers.base import AIProviderResponse
from backend.application.assistant import service as assistant_module
from backend.application.assistant.service import AssistantService


class FakeData:
    def __init__(self, *, deal: bool = True) -> None:
        self.deal = deal
        self.llm_calls: list[tuple] = []

    async def find_deals(self, question: str, limit: int = 3):
        if not self.deal:
            return []
        return [{"deal_id": "d-1", "deal_number": "127-Д", "address_raw": "СПб, Тестовая 1"}]

    async def deal_card(self, deal_id: str):
        return {
            "deal": {
                "deal_id": "d-1",
                "deal_number": "127-Д",
                "deal_stage": "CLOSING",
                "transaction_price": 1000000,
                "commission_expected": 30000,
                "commission_agreed": 25000,
            },
            "payments": [{"payment_id": "p-1", "allocation_type": "commission_income", "allocation_amount": 25000}],
            "commission_income_allocated": 25000,
            "documents": [{"document_id": "doc-1", "title": "ДКП"}],
            "missing_documents": [{"label": "Акт приёма-передачи"}],
        }

    async def find_properties(self, question: str, limit: int = 5):
        return []

    async def find_clients(self, question: str, limit: int = 5):
        return []

    async def find_documents(self, question: str, limit: int = 5):
        return []

    async def review_overview(self):
        return {
            "pending_question_count": 0,
            "pending_questions": [],
            "needs_review_count": 0,
            "needs_review": [],
            "uncreated_deals_count": 0,
            "uncreated_deals": [],
        }

    async def commissions_summary(self, date_from=None, date_to=None):
        self.llm_calls.append(("commissions", date_from, date_to))
        return {
            "totals": {"commission_total": 25000, "commission_allocations": 1},
            "top_deals": [{"deal_number": "127-Д", "commission": 25000}],
            "by_tax_treatment": [{"tax_treatment": "taxable_income", "amount": 25000}],
        }

    async def overview(self):
        return {"deals_total": 1, "deals_open": 1, "commission_expected_total": 30000}


def make_service(data: FakeData):
    service = AssistantService(
        session=object(), tenant_id="t-1", organization_id="o-1", user_id="u-1"
    )
    service._data = data
    traces: list[dict] = []

    async def fake_trace(correlation_id, question, facts, sources, answer, llm_meta):
        traces.append(
            {
                "correlation_id": correlation_id,
                "question": question,
                "facts": facts,
                "sources": sources,
                "answer": answer,
                "llm": llm_meta,
            }
        )

    service._trace = fake_trace
    return service, traces


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_route(task_type, prompt, system_prompt="", correlation_id="", **kwargs):
        calls.append(
            {
                "task_type": task_type,
                "prompt": prompt,
                "system_prompt": system_prompt,
                "correlation_id": correlation_id,
            }
        )
        return AIProviderResponse(
            content="Комиссия по сделке 127-Д — 25000 руб. (источник: app.payment_allocations).",
            provider="qwen",
            model_name="qwen4",
            task_type="chat",
            status="success",
            latency_ms=42,
            prompt_tokens=120,
            completion_tokens=24,
        )

    monkeypatch.setattr(assistant_module, "route", fake_route)
    return calls


async def test_ask_calls_router_with_facts_and_returns_sources(captured) -> None:
    service, traces = make_service(FakeData())
    result = await service.ask("Какая комиссия по сделке 127-Д?")
    assert captured, "LLM router must be called"
    call = captured[0]
    assert call["task_type"].value == "chat"
    assert "ТОЛЬКО" in call["system_prompt"]
    prompt = call["prompt"]
    assert "ВОПРОС ПОЛЬЗОВАТЕЛЯ" in prompt
    assert "127-Д" in prompt
    assert "25000" in prompt
    assert "commission_summary" in prompt
    assert "Акт приёма-передачи" in prompt
    assert result["answer"].startswith("Комиссия по сделке 127-Д")
    assert {"type": "deal", "id": "d-1"} in [
        {"type": s["type"], "id": s["id"]} for s in result["sources"]
    ]
    assert result["llm"]["status"] == "ok"
    assert result["llm"]["provider"] == "qwen"
    assert result["llm"]["latency_ms"] == 42
    assert result["correlation_id"]
    assert traces and traces[0]["sources"] == result["sources"]


async def test_no_entity_match_returns_not_found_without_llm(captured) -> None:
    service, traces = make_service(FakeData(deal=False))
    result = await service.ask("Расскажи про сделку 999999 Абракадабра")
    assert not captured, "LLM must not be called when nothing was found"
    assert "не найдено" in result["answer"].lower()
    assert result["llm"]["status"] == "skipped"
    assert traces


async def test_llm_error_falls_back_to_deterministic_facts(monkeypatch) -> None:
    async def failing_route(*args, **kwargs):
        return AIProviderResponse(
            content="",
            provider="qwen",
            model_name="qwen4",
            status="error",
            error_message="connection refused",
            latency_ms=5,
        )

    monkeypatch.setattr(assistant_module, "route", failing_route)
    service, traces = make_service(FakeData())
    result = await service.ask("Какая комиссия по сделке 127-Д?")
    assert result["llm"]["status"] == "error"
    assert "connection refused" in result["llm"]["error"]
    assert "127-Д" in result["answer"]
    assert "25000" in result["answer"]
    assert "LLM недоступна" in result["answer"]
    assert traces and traces[0]["llm"]["status"] == "error"


async def test_route_exception_is_handled(monkeypatch) -> None:
    async def exploding_route(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(assistant_module, "route", exploding_route)
    service, _ = make_service(FakeData())
    result = await service.ask("Покажи объект Тестовая 1")
    assert result["llm"]["status"] == "error"
    assert "boom" in result["llm"]["error"]
    assert result["answer"]


async def test_prompt_version_is_traced(captured) -> None:
    service, traces = make_service(FakeData())
    await service.ask("Какая комиссия по сделке 127-Д?")
    prompt = captured[0]["prompt"]
    assert "Версия промпта: v1" in prompt
    assert json.loads(json.dumps(traces[0]["facts"], ensure_ascii=False))
