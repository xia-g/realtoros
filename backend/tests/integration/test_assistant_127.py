"""Приёмка помощника на реальной БД reos_opr127: выборки, источники, трассировка.

LLM в этом тесте подменена (unit-граница); SQL-выборки и запись ai_call_log —
настоящие. Требует БД, собранную через bootstrap_test_db (124–127).
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.ai.providers.base import AIProviderResponse
from backend.application import assistant as assistant_pkg  # noqa: F401
from backend.application.assistant import service as assistant_module
from backend.application.assistant.service import AssistantService
from backend.application.operation_review import OperationReviewService

DB_URL = os.environ.get(
    "OPERATION_REVIEW_DATABASE_URL",
    "postgresql+asyncpg://postgres@127.0.0.1:5432/reos_opr127",
)


async def _db_available() -> bool:
    try:
        engine = create_async_engine(DB_URL, pool_pre_ping=True)
        async with engine.connect() as conn:
            await conn.execute(
                text("SELECT 1 FROM app.operation_review_tasks LIMIT 1")
            )
        await engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def db_ready():
    if not asyncio.run(_db_available()):
        pytest.skip(f"assistant DB is not available: {DB_URL}")


@pytest.fixture
async def ctx(db_ready):
    engine = create_async_engine(DB_URL)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        tenant_id = uuid4()
        user_id = uuid4()
        run_suffix = uuid4().hex[:7]
        cadastral = f"78:34:{run_suffix}"
        property_id = uuid4()
        client_id = uuid4()
        deal_id = uuid4()
        payment_id = uuid4()
        allocation_id = uuid4()
        document_id = uuid4()

        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name) "
                "VALUES (:id, :email, 'Assist', 'Test')"
            ),
            {"id": user_id, "email": f"assist-{user_id}@example.test"},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type) "
                "VALUES (:id, 'AssistOrg', 'AGENCY')"
            ),
            {"id": tenant_id},
        )
        await session.execute(
            text("SELECT set_config('app.current_user_id', :u, false)"), {"u": str(user_id)}
        )
        await session.execute(
            text("SELECT set_config('app.current_tenant_id', :t, false)"),
            {"t": str(tenant_id)},
        )
        await session.execute(text("SELECT set_config('app.current_actor_type', 'SERVICE', false)"))
        await session.execute(
            text(
                "INSERT INTO app.properties (property_id, tenant_id, property_type, status, "
                "address_raw, address_parsed, total_area, cadastral_number) "
                "VALUES (:id, :tenant_id, 'APARTMENT', 'ACTIVE', "
                f"'СПб, ул. Озёрная, д. 7 {run_suffix}', '{{}}'::jsonb, 62.5, :cadastral)"
            ),
            {"id": property_id, "tenant_id": tenant_id, "cadastral": cadastral},
        )
        await session.execute(
            text(
                "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, "
                "client_type, qualification_status) "
                "VALUES (:id, :tenant_id, 'Иван', 'Петров', '+79990001122', 'INDIVIDUAL', 'ACTIVE')"
            ),
            {"id": client_id, "tenant_id": tenant_id},
        )
        await session.execute(
            text(
                "INSERT INTO app.deals (deal_id, tenant_id, deal_number, property_id, "
                "lead_agent_id, transaction_price, commission_expected, commission_agreed) "
                "VALUES (:id, :tenant_id, '77-ОЗ', :property_id, :user_id, 5000000, 150000, 120000)"
            ),
            {
                "id": deal_id,
                "tenant_id": tenant_id,
                "property_id": property_id,
                "user_id": user_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO app.deal_parties (deal_id, tenant_id, role, client_id) "
                "VALUES (:deal_id, :tenant_id, 'BUYER', :client_id)"
            ),
            {"deal_id": deal_id, "tenant_id": tenant_id, "client_id": client_id},
        )
        await session.execute(
            text(
                "INSERT INTO app.deal_payments (payment_id, tenant_id, amount, paid_at, direction, "
                "method, payment_type, source_type, source_document_id, description, recording_state, created_by) "
                "VALUES (:id, :tenant_id, 120000, :paid_at, 'in', 'bank_transfer', 'commission_income', "
                "'bank_statement', 'doc-77', 'Комиссия по сделке 77-ОЗ', 'posted', :user_id)"
            ),
            {
                "id": payment_id,
                "tenant_id": tenant_id,
                "paid_at": date(2026, 12, 10),
                "user_id": user_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO app.payment_allocations (allocation_id, payment_id, tenant_id, deal_id, "
                "allocation_type, amount) "
                "VALUES (:id, :payment_id, :tenant_id, :deal_id, 'commission_income', 120000)"
            ),
            {
                "id": allocation_id,
                "payment_id": payment_id,
                "tenant_id": tenant_id,
                "deal_id": deal_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO app.payment_tax_assessments (assessment_id, payment_id, allocation_id, "
                "tenant_id, tax_treatment, tax_recognition_date, tax_basis, assessed_by) "
                "VALUES (:id, :payment_id, :allocation_id, :tenant_id, 'taxable_income', "
                ":paid_at, 'Комиссионное вознаграждение', :user_id)"
            ),
            {
                "id": uuid4(),
                "payment_id": payment_id,
                "allocation_id": allocation_id,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "paid_at": date(2026, 12, 10),
            },
        )
        await session.execute(
            text(
                "INSERT INTO app.documents (document_id, tenant_id, deal_id, document_type, title, "
                "lifecycle_state, created_by) "
                "VALUES (:id, :tenant_id, :deal_id, 'DKP', 'Договор купли-продажи 77-ОЗ', "
                "'ACCEPTED', :user_id)"
            ),
            {
                "id": document_id,
                "tenant_id": tenant_id,
                "deal_id": deal_id,
                "user_id": user_id,
            },
        )
        review = await OperationReviewService(session).record_operation(
            tenant_id=tenant_id,
            source_type="payment_order",
            source_document_id="po-77",
            direction="out",
            amount=Decimal("15000"),
            counterparty="ООО «Банк»",
            payer="Петров Иван Сергеевич",
            recipient="ООО «Банк»",
            purpose="Комиссия банка",
            actor_id=user_id,
        )
        assert review is not None
        await session.commit()
        yield {
            "session": session,
            "tenant_id": tenant_id,
            "organization_id": str(tenant_id),
            "user_id": user_id,
            "deal_id": deal_id,
            "payment_id": payment_id,
            "document_id": document_id,
            "property_id": property_id,
            "client_id": client_id,
            "review_id": review["task_id"],
            "cadastral": cadastral,
        }
        await session.close()
    await engine.dispose()


@pytest.fixture
def fake_llm(monkeypatch):
    calls: list[str] = []

    async def fake_route(task_type, prompt, system_prompt="", correlation_id="", **kwargs):
        calls.append(prompt)
        return AIProviderResponse(
            content="Комиссия по сделке 77-ОЗ составляет 120000 руб. (источники: сделка 77-ОЗ, платёж).",
            provider="qwen",
            model_name="qwen4",
            status="success",
            latency_ms=17,
            prompt_tokens=200,
            completion_tokens=30,
        )

    monkeypatch.setattr(assistant_module, "route", fake_route)
    return calls


async def test_deal_and_commission_question(ctx, fake_llm) -> None:
    service = AssistantService(
        ctx["session"],
        tenant_id=ctx["tenant_id"],
        organization_id=ctx["organization_id"],
        user_id=ctx["user_id"],
    )
    result = await service.ask("Какая комиссия по сделке 77-ОЗ?")
    assert fake_llm, "LLM route must be called"
    assert "77-ОЗ" in fake_llm[0]
    assert "Озёрная" in fake_llm[0]
    assert "120000" in fake_llm[0]
    assert "taxable_income" in fake_llm[0]
    assert result["llm"]["status"] == "ok"
    deal_sources = [s for s in result["sources"] if s["type"] == "deal"]
    assert any(s["id"] == str(ctx["deal_id"]) for s in deal_sources)
    doc_sources = [s for s in result["sources"] if s["type"] == "document"]
    assert any(s["id"] == str(ctx["document_id"]) for s in doc_sources)
    assert result["data"]["deals"][0]["commission_income_allocated"] == 120000.0
    assert result["data"]["deals"][0]["documents"][0]["title"] == "Договор купли-продажи 77-ОЗ"
    await ctx["session"].commit()

    trace = (
        await ctx["session"].execute(
            text(
                "SELECT status, provider, model_name, task_type, metadata FROM app.ai_call_log "
                "WHERE correlation_id = :cid"
            ),
            {"cid": result["correlation_id"]},
        )
    ).mappings().first()
    assert trace is not None
    assert trace["status"] == "ok"
    assert trace["task_type"] == "assistant_chat"
    assert trace["metadata"]["question"] == "Какая комиссия по сделке 77-ОЗ?"
    assert trace["metadata"]["sources"]
    assert "deal_card" in {c["tool"] for c in trace["metadata"]["tool_calls"]}


async def test_property_client_and_review_questions(ctx, fake_llm) -> None:
    service = AssistantService(
        ctx["session"],
        tenant_id=ctx["tenant_id"],
        organization_id=ctx["organization_id"],
        user_id=ctx["user_id"],
    )
    prop = await service.ask("Покажи объект Озёрная 7")
    assert any(s["type"] == "property" for s in prop["sources"])
    assert prop["data"]["properties"][0]["cadastral_number"] == ctx["cadastral"]
    await ctx["session"].commit()

    client = await service.ask("Данные клиента Петров")
    assert any(s["type"] == "client" for s in client["sources"])
    assert client["data"]["clients"][0]["phone"] == "+79990001122"
    await ctx["session"].commit()

    review = await service.ask("Какие операции ждут ответа по контуру?")
    assert review["data"]["operation_review"]["pending_question_count"] >= 1
    pending_ids = [
        item["task_id"]
        for item in review["data"]["operation_review"]["pending_questions"]
    ]
    assert ctx["review_id"] in pending_ids
    await ctx["session"].commit()


async def test_unknown_entity_returns_no_answer(ctx, fake_llm) -> None:
    service = AssistantService(
        ctx["session"],
        tenant_id=ctx["tenant_id"],
        organization_id=ctx["organization_id"],
        user_id=ctx["user_id"],
    )
    before = len(fake_llm)
    result = await service.ask("Покажи сделку Крокодил-999 Абракадабра")
    assert len(fake_llm) == before
    assert "не найдено" in result["answer"].lower()
    await ctx["session"].commit()
