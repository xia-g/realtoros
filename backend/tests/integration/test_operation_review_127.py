"""Приёмка 127: минизадачи разбора операций и контур белая/серая.

Требует БД, собранную через bootstrap_test_db (миграция 127). По умолчанию —
postgresql+asyncpg://postgres@127.0.0.1:5432/reos_opr127; переопределяется
переменной OPERATION_REVIEW_DATABASE_URL. Без доступной БД тесты пропускаются.
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.application.operation_review import (
    CONTOUR_GREY,
    CONTOUR_WHITE,
    QUESTION_CONTOUR,
    QUESTION_LINK_DEAL,
    SOURCE_BANK_STATEMENT,
    SOURCE_PAYMENT_ORDER,
    STATUS_NEEDS_REVIEW,
    STATUS_PENDING_QUESTION,
    STATUS_RESOLVED,
    OperationReviewService,
)
from backend.application.bank_statement_cycle import BankStatementService

DB_URL = os.environ.get(
    "OPERATION_REVIEW_DATABASE_URL",
    "postgresql+asyncpg://postgres@127.0.0.1:5432/reos_opr127",
)


async def _db_available() -> bool:
    try:
        engine = create_async_engine(DB_URL, pool_pre_ping=True)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM app.operation_review_tasks LIMIT 1"))
        await engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def db_ready():
    if not asyncio.run(_db_available()):
        pytest.skip(f"review DB is not available: {DB_URL}")


@pytest.fixture
async def ctx(db_ready):
    engine = create_async_engine(DB_URL)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        tenant_id = uuid4()
        user_id = uuid4()
        property_id = uuid4()
        deal_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name) "
                "VALUES (:id, :email, 'T', 'T')"
            ),
            {"id": user_id, "email": f"rev-{user_id}@example.test"},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type) "
                "VALUES (:id, 'Review', 'AGENCY')"
            ),
            {"id": tenant_id},
        )
        await session.execute(text("SELECT set_config('app.current_user_id', :u, false)"), {"u": str(user_id)})
        await session.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tenant_id)})
        await session.execute(text("SELECT set_config('app.current_actor_type', 'SERVICE', false)"))
        await session.execute(
            text(
                """
                INSERT INTO app.properties (
                    property_id, tenant_id, property_type, status,
                    address_raw, address_parsed, total_area
                )
                VALUES (:id, :tenant_id, 'APARTMENT', 'ACTIVE',
                        'СПб, ул. Тестовая, д. 1', '{}'::jsonb, 50)
                """
            ),
            {"id": property_id, "tenant_id": tenant_id},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.deals (
                    deal_id, tenant_id, deal_number, property_id,
                    lead_agent_id, transaction_price
                )
                VALUES (:id, :tenant_id, '127-Д', :property_id, :user_id, 1000000)
                """
            ),
            {
                "id": deal_id,
                "tenant_id": tenant_id,
                "property_id": property_id,
                "user_id": user_id,
            },
        )
        await session.commit()
        yield {
            "session": session,
            "service": OperationReviewService(session),
            "tenant_id": tenant_id,
            "actor_id": user_id,
            "deal_id": deal_id,
        }
        await session.close()
    await engine.dispose()


async def test_statement_rows_create_review_tasks_and_uncreated_deals(ctx) -> None:
    svc: OperationReviewService = ctx["service"]
    tenant_id = ctx["tenant_id"]
    first = await svc.record_operation(
        tenant_id=tenant_id,
        source_type=SOURCE_BANK_STATEMENT,
        source_document_id="doc-127",
        line_number=1,
        operation_date=date(2026, 12, 1),
        direction="in",
        amount=Decimal("150000.00"),
        counterparty="ООО «Ромашка»",
        purpose="Оплата по договору № 127-Д",
        contract_number="127-Д",
        payment_type="deal_payment",
        actor_id=ctx["actor_id"],
    )
    assert first is not None
    assert first["contour"] == CONTOUR_WHITE
    assert first["contour_source"] == "rule"
    assert first["status"] == STATUS_NEEDS_REVIEW
    assert first["question_code"] == QUESTION_LINK_DEAL
    assert first["analysis"]["needs_deal"] is True

    duplicate = await svc.record_operation(
        tenant_id=tenant_id,
        source_type=SOURCE_BANK_STATEMENT,
        source_document_id="doc-127",
        line_number=1,
        direction="in",
        amount=Decimal("150000.00"),
    )
    assert duplicate is None
    await ctx["session"].commit()

    uncreated = await svc.uncreated_deals(tenant_id=tenant_id)
    assert uncreated["total"] == 1
    assert uncreated["items"][0]["task_id"] == first["task_id"]

    linked = await svc.answer_task(
        tenant_id=tenant_id,
        task_id=first["task_id"],
        deal_id=str(ctx["deal_id"]),
        actor_id=ctx["actor_id"],
    )
    assert linked is not None
    assert linked["deal_id"] == str(ctx["deal_id"])
    assert linked["status"] == STATUS_RESOLVED
    assert linked["question_code"] is None
    await ctx["session"].commit()

    assert (await svc.uncreated_deals(tenant_id=tenant_id))["total"] == 0


async def test_individual_payment_order_asks_white_or_grey(ctx) -> None:
    svc: OperationReviewService = ctx["service"]
    tenant_id = ctx["tenant_id"]
    task = await svc.record_operation(
        tenant_id=tenant_id,
        source_type=SOURCE_PAYMENT_ORDER,
        source_document_id="po-127",
        line_number=1,
        operation_date=date(2026, 12, 2),
        direction="out",
        amount=Decimal("50000.00"),
        counterparty="ООО «Ромашка»",
        purpose="Оплата по договору",
        payment_type="commission",
        payer="Иванов Иван Иванович",
        recipient="ООО «Ромашка»",
        actor_id=ctx["actor_id"],
    )
    assert task is not None
    assert task["contour"] is None
    assert task["status"] == STATUS_PENDING_QUESTION
    assert task["question_code"] == QUESTION_CONTOUR
    await ctx["session"].commit()

    answered = await svc.answer_task(
        tenant_id=tenant_id,
        task_id=task["task_id"],
        contour=CONTOUR_GREY,
        actor_id=ctx["actor_id"],
        note="комиссия в сером контуре",
    )
    assert answered is not None
    assert answered["contour"] == CONTOUR_GREY
    assert answered["contour_source"] == "user"
    assert answered["status"] == STATUS_RESOLVED
    assert answered["analysis"]["user_note"] == "комиссия в сером контуре"
    await ctx["session"].commit()

    listed = await svc.list_tasks(tenant_id=tenant_id, contour=CONTOUR_GREY)
    assert listed["total"] == 1
    assert listed["items"][0]["task_id"] == task["task_id"]


async def test_statement_process_creates_review_task(ctx) -> None:
    session = ctx["session"]
    tenant_id = ctx["tenant_id"]
    service = BankStatementService(session, actor_id=ctx["actor_id"])
    summary = await service.process(
        document_id="doc-127-process",
        tenant_id=tenant_id,
        rows=[
            {
                "number": 1,
                "operation_date": "2026-12-04",
                "document_number": "п/п 1",
                "purpose": "Оплата по договору № 999-НЕСУЩ",
                "counterparty": "ООО «Ромашка»",
                "contract_number": "999-НЕСУЩ",
                "debit": "0",
                "credit": "125000.00",
            }
        ],
        create_drafts=False,
    )
    assert summary["transactions"] == 1
    assert summary["errors"] == []
    await session.commit()

    listed = await OperationReviewService(session).list_tasks(
        tenant_id=tenant_id,
        document_id="doc-127-process",
    )
    assert listed["total"] == 1
    task = listed["items"][0]
    assert task["source_type"] == SOURCE_BANK_STATEMENT
    assert task["line_number"] == 1
    assert task["contour"] == CONTOUR_WHITE
    assert task["direction"] == "in"
    assert task["amount"] == 125000.0

    # Повторная обработка того же документа не дублирует строку и минизадачу.
    again = await service.process(
        document_id="doc-127-process",
        tenant_id=tenant_id,
        rows=[
            {
                "number": 1,
                "operation_date": "2026-12-04",
                "document_number": "п/п 1",
                "purpose": "Оплата по договору № 999-НЕСУЩ",
                "counterparty": "ООО «Ромашка»",
                "contract_number": "999-НЕСУЩ",
                "debit": "0",
                "credit": "125000.00",
            }
        ],
        create_drafts=False,
    )
    assert again["transactions"] == 1
    await session.commit()
    assert (
        await OperationReviewService(session).list_tasks(
            tenant_id=tenant_id,
            document_id="doc-127-process",
        )
    )["total"] == 1


async def test_answer_validation(ctx) -> None:
    svc: OperationReviewService = ctx["service"]
    tenant_id = ctx["tenant_id"]
    task = await svc.record_operation(
        tenant_id=tenant_id,
        source_type=SOURCE_BANK_STATEMENT,
        source_document_id="doc-127-out",
        line_number=1,
        operation_date=date(2026, 12, 3),
        direction="out",
        amount=Decimal("1000.00"),
        counterparty="ООО «Поставщик»",
        payment_type="supplier_payment",
    )
    assert task is not None
    await ctx["session"].commit()
    with pytest.raises(ValueError):
        await svc.answer_task(tenant_id=tenant_id, task_id=task["task_id"], contour="blue")
    with pytest.raises(ValueError):
        await svc.answer_task(tenant_id=tenant_id, task_id=task["task_id"], deal_id=str(uuid4()))
    missing = await svc.answer_task(tenant_id=tenant_id, task_id=str(uuid4()), status="dismissed")
    assert missing is None
