"""Приёмка миграции 124 (PAYMENT_MIGRATION_124_ACCEPTANCE.md): сценарии A1–A12.

Требует БД, собранную через bootstrap_test_db (миграция 124). По умолчанию —
postgresql+asyncpg://postgres@127.0.0.1:5432/reos_pay124; переопределяется
переменной PAYMENT_ACCEPTANCE_DATABASE_URL. Без доступной БД тесты пропускаются.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.application.payment_domain import (
    AssessmentDecision,
    PaymentInput,
    PaymentRecordingService,
    TaxProjection,
    VATTreatmentService,
    classify_payment,
)
from backend.application.payment_domain.recording import AllocationInput
from backend.platform.errors.base import DomainInvariantError

DB_URL = os.environ.get(
    "PAYMENT_ACCEPTANCE_DATABASE_URL",
    "postgresql+asyncpg://postgres@127.0.0.1:5432/reos_pay124",
)


async def _db_available() -> bool:
    try:
        engine = create_async_engine(DB_URL, pool_pre_ping=True)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM app.payment_allocations LIMIT 1"))
        await engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def db_ready():
    import asyncio

    if not asyncio.run(_db_available()):
        pytest.skip(f"acceptance DB is not available: {DB_URL}")


@pytest.fixture
async def ctx(db_ready):
    engine = create_async_engine(DB_URL)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        tenant_id = uuid4()
        user_id = uuid4()
        property_id = uuid4()
        deal_id = uuid4()
        deal2_id = uuid4()
        await session.execute(
            text("INSERT INTO public.users (user_id, email, first_name, last_name) VALUES (:id, :email, 'T', 'T')"),
            {"id": user_id, "email": f"acc-{user_id}@example.test"},
        )
        await session.execute(
            text("INSERT INTO public.tenants (tenant_id, name, tenant_type) VALUES (:id, 'Acceptance', 'AGENCY')"),
            {"id": tenant_id},
        )
        await session.execute(
            text("SELECT set_config('app.current_user_id', :u, false)"), {"u": str(user_id)}
        )
        await session.execute(
            text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tenant_id)}
        )
        await session.execute(
            text("SELECT set_config('app.current_actor_type', 'SERVICE', false)")
        )
        for pid in (property_id,):
            await session.execute(
                text(
                    """
                    INSERT INTO app.properties (property_id, tenant_id, property_type, status, address_raw, address_parsed, total_area)
                    VALUES (:id, :tenant_id, 'APARTMENT', 'ACTIVE', 'СПб, ул. Тестовая, д. 1', '{}'::jsonb, 50)
                    """
                ),
                {"id": pid, "tenant_id": tenant_id},
            )
        for did, num in ((deal_id, "A-1"), (deal2_id, "A-2")):
            await session.execute(
                text(
                    """
                    INSERT INTO app.deals (deal_id, tenant_id, deal_number, property_id, lead_agent_id, transaction_price)
                    VALUES (:id, :tenant_id, :num, :property_id, :user_id, 1000000)
                    """
                ),
                {"id": did, "tenant_id": tenant_id, "num": num, "property_id": property_id, "user_id": user_id},
            )
        await session.commit()
        yield {
            "session": session,
            "service": PaymentRecordingService(session),
            "tenant_id": tenant_id,
            "actor_id": user_id,
            "deal_id": deal_id,
            "deal2_id": deal2_id,
        }
        await session.close()
    await engine.dispose()


def _base(ctx, **kw) -> PaymentInput:
    defaults = dict(
        tenant_id=ctx["tenant_id"],
        actor_id=ctx["actor_id"],
        amount=Decimal("100000"),
        paid_at=date(2026, 12, 1),
        direction="in",
        method="bank_transfer",
        payment_type="commission_income",
        description="acceptance",
    )
    defaults.update(kw)
    return PaymentInput(**defaults)


async def _count(session, sql, **params) -> int:
    return int((await session.execute(text(sql), params)).scalar() or 0)


async def test_a1_partial_commission(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(
            ctx,
            amount=Decimal("100000"),
            contract_id="C-1",
            allocations=[
                AllocationInput(Decimal("60000"), ctx["deal_id"], "commission_income", "C-1"),
                AllocationInput(Decimal("40000"), ctx["deal_id"], "principal_transit", "C-1"),
            ],
        )
    )
    await session.commit()
    assert res.state == "posted"
    treatments = (
        await session.execute(
            text(
                "SELECT tax_treatment, amount FROM app.payment_allocations a JOIN app.payment_tax_assessments t "
                "ON t.allocation_id = a.allocation_id WHERE a.payment_id = CAST(:id AS uuid) ORDER BY amount DESC"
            ),
            {"id": str(res.payment_id)},
        )
    ).all()
    assert treatments == [("taxable_income", Decimal("60000.00")), ("transit", Decimal("40000.00"))]
    summary = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    assert summary["income"] == Decimal("60000.00")
    assert summary["excluded"] == Decimal("40000.00")


async def test_a2_one_payment_two_deals(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(
            ctx,
            amount=Decimal("50000"),
            contract_id="C-2",
            allocations=[
                AllocationInput(Decimal("30000"), ctx["deal_id"], "commission_income", "C-2"),
                AllocationInput(Decimal("20000"), ctx["deal2_id"], "commission_income", "C-2"),
            ],
        )
    )
    await session.commit()
    assert res.state == "posted"
    total = (
        await session.execute(
            text("SELECT SUM(amount) FROM app.payment_allocations WHERE payment_id = CAST(:id AS uuid)"),
            {"id": str(res.payment_id)},
        )
    ).scalar()
    assert total == Decimal("50000.00")


async def test_a3_split_purposes(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(
            ctx,
            amount=Decimal("120000"),
            contract_id="C-3",
            allocations=[
                AllocationInput(Decimal("20000"), ctx["deal_id"], "commission_income", "C-3"),
                AllocationInput(Decimal("100000"), ctx["deal_id"], "client_deposit", "C-3"),
            ],
        )
    )
    await session.commit()
    n = await _count(
        session,
        "SELECT COUNT(*) FROM app.payment_allocations WHERE payment_id = CAST(:id AS uuid)",
        id=str(res.payment_id),
    )
    assert n == 2
    summary = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    assert summary["income"] == Decimal("20000.00")  # своя аллокация комиссии; задаток non_taxable


async def test_a4_partial_refund(ctx):
    session, service = ctx["session"], ctx["service"]
    original = await service.record(_base(ctx, amount=Decimal("60000"), contract_id="C-4"))
    await session.commit()
    refund = await service.record(
        _base(
            ctx,
            amount=Decimal("20000"),
            direction="out",
            payment_type="refund",
            related_payment_id=original.payment_id,
            description="частичный возврат комиссии",
        )
    )
    await session.commit()
    assert refund.state == "posted"
    summary = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    assert summary["refunds"] >= Decimal("20000.00")
    with pytest.raises(DomainInvariantError):
        await service.record(
            _base(
                ctx,
                amount=Decimal("50000"),
                direction="out",
                payment_type="refund",
                related_payment_id=original.payment_id,
            )
        )
        await session.commit()
    await session.rollback()


async def test_a5_reimport_no_duplicate(ctx):
    session, service = ctx["session"], ctx["service"]
    doc = f"stmt-{uuid4()}"
    first = await service.record(
        _base(ctx, source_type="bank_statement", source_document_id=doc, source_line_id="1")
    )
    await session.commit()
    second = await service.record(
        _base(ctx, source_type="bank_statement", source_document_id=doc, source_line_id="1")
    )
    await session.commit()
    assert second.duplicate is True and second.payment_id == first.payment_id
    n = await _count(
        session,
        "SELECT COUNT(*) FROM app.deal_payments WHERE source_document_id = :doc",
        doc=doc,
    )
    assert n == 1
    # непроведённая строка (без чека) сохраняется и находится
    pending_line = await service.record(
        _base(
            ctx,
            source_type="bank_statement",
            source_document_id=doc,
            source_line_id="2",
            method="cash",
            payment_type="commission_income",
        )
    )
    await session.commit()
    assert pending_line.state == "classified"
    again = await service.record(
        _base(
            ctx,
            source_type="bank_statement",
            source_document_id=doc,
            source_line_id="2",
            method="cash",
            payment_type="commission_income",
        )
    )
    assert again.duplicate is True and again.state == "classified"


async def test_a6_reclassify_after_posted(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(ctx, amount=Decimal("40000"), payment_type="principal_transit", contract_id="C-6")
    )
    await session.commit()
    outcome = await service.reclassify(
        tenant_id=ctx["tenant_id"],
        payment_id=res.payment_id,
        new_treatment="taxable_income",
        recognition_date=date(2026, 12, 5),
        basis="Проверка договора: операция — наша комиссия",
        decided_by=ctx["actor_id"],
        reason="Ошибка категории",
    )
    await session.commit()
    statuses = (
        await session.execute(
            text(
                "SELECT status, tax_treatment FROM app.payment_tax_assessments "
                "WHERE payment_id = CAST(:id AS uuid) ORDER BY assessed_at"
            ),
            {"id": str(res.payment_id)},
        )
    ).all()
    assert ("superseded", "transit") in [tuple(r) for r in statuses]
    assert ("active", "taxable_income") in [tuple(r) for r in statuses]
    assert len(outcome["corrected_entry_ids"]) == 2
    events = await _count(
        session,
        "SELECT COUNT(*) FROM app.payment_reclassification_events WHERE payment_id = CAST(:id AS uuid)",
        id=str(res.payment_id),
    )
    assert events == 1


async def test_a7_closed_deal_correction(ctx):
    session, service = ctx["session"], ctx["service"]
    await session.execute(
        text("UPDATE app.deals SET deal_stage = 'COMPLETED' WHERE deal_id = CAST(:id AS uuid)"),
        {"id": ctx["deal2_id"]},
    )
    await session.commit()
    doc = f"closed-{uuid4()}"
    res = await service.record(
        _base(
            ctx,
            amount=Decimal("30000"),
            contract_id="C-7",
            source_type="bank_statement",
            source_document_id=doc,
            source_line_id="1",
            allocations=[AllocationInput(Decimal("30000"), ctx["deal2_id"], "commission_income", "C-7")],
        )
    )
    await session.commit()
    # повторное «закрытие» (повторная проводка того же платежа) не создаёт второй записи
    dup = await service.record(
        _base(
            ctx,
            amount=Decimal("30000"),
            contract_id="C-7",
            source_type="bank_statement",
            source_document_id=doc,
            source_line_id="1",
            allocations=[AllocationInput(Decimal("30000"), ctx["deal2_id"], "commission_income", "C-7")],
        )
    )
    assert dup.duplicate is True
    # корректировка закрытой сделки возможна
    out = await service.reclassify(
        tenant_id=ctx["tenant_id"],
        payment_id=res.payment_id,
        new_treatment="pending_confirmation",
        recognition_date=date(2026, 12, 6),
        basis="Запрошено подтверждение",
        decided_by=ctx["actor_id"],
        reason="Корректировка закрытой сделки",
    )
    await session.commit()
    assert out["event_id"]


def res_source_doc(res):
    return res.source_document_id if hasattr(res, "source_document_id") else None


async def test_a8_contract_block(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(ctx, amount=Decimal("70000"), payment_type="principal_transit", contract_id=None)
    )
    await session.commit()
    assert res.state == "classified" and res.ledger_entry_id is None
    treatment = (
        await session.execute(
            text(
                "SELECT tax_treatment FROM app.payment_tax_assessments "
                "WHERE payment_id = CAST(:id AS uuid) AND status = 'active'"
            ),
            {"id": str(res.payment_id)},
        )
    ).scalar()
    assert treatment == "pending_confirmation"
    n = await _count(
        session,
        "SELECT COUNT(*) FROM app.ledger_entries WHERE payment_id = CAST(:id AS uuid)",
        id=str(res.payment_id),
    )
    assert n == 0


async def test_a9_cash_kkt(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(ctx, amount=Decimal("15000"), method="cash", payment_type="commission_income")
    )
    await session.commit()
    assert res.state == "classified"
    out = await service.reclassify(
        tenant_id=ctx["tenant_id"],
        payment_id=res.payment_id,
        new_treatment="taxable_income",
        recognition_date=date(2026, 12, 10),
        basis="Кассовый чек ККТ",
        decided_by=ctx["actor_id"],
        reason="Предъявлен фискальный документ",
        kkt_document_ref="KKT-0001",
    )
    await session.commit()
    state = (
        await session.execute(
            text("SELECT recording_state FROM app.deal_payments WHERE payment_id = CAST(:id AS uuid)"),
            {"id": str(res.payment_id)},
        )
    ).scalar()
    assert state == "posted" and out["new_assessment_id"]
    decision = classify_payment(
        payment_type="commission_income", method="cash", paid_at=date(2026, 12, 10),
        kkt_document_ref="KKT-0001",
    )
    assert decision.tax_treatment == "taxable_income"
    assert "KKT-0001" in decision.tax_basis


async def test_a10_error_rolls_back(ctx):
    session, service = ctx["session"], ctx["service"]
    bad_tenant = uuid4()
    with pytest.raises(Exception):
        await service.record(_base(ctx, tenant_id=bad_tenant))
    await session.rollback()
    n = await _count(
        session,
        "SELECT COUNT(*) FROM app.deal_payments WHERE tenant_id = CAST(:t AS uuid)",
        t=str(bad_tenant),
    )
    assert n == 0


async def test_a11_deposit_balance(ctx):
    session, service = ctx["session"], ctx["service"]
    dep = await service.record(
        _base(
            ctx,
            amount=Decimal("100000"),
            payment_type="client_deposit",
            contract_id="DEP-1",
            allocations=[AllocationInput(Decimal("100000"), ctx["deal_id"], "client_deposit", "DEP-1")],
        )
    )
    await session.commit()
    offset = await service.record(
        _base(
            ctx,
            amount=Decimal("60000"),
            payment_type="deposit_offset",
            contract_id="DEP-1",
            allocations=[AllocationInput(Decimal("60000"), ctx["deal_id"], "deposit_offset", "DEP-1")],
        )
    )
    await session.commit()
    refund = await service.record(
        _base(
            ctx,
            amount=Decimal("20000"),
            direction="out",
            payment_type="refund",
            related_payment_id=dep.payment_id,
            allocations=[AllocationInput(Decimal("20000"), ctx["deal_id"], "refund", "DEP-1")],
        )
    )
    await session.commit()
    assert offset.state == "posted" and refund.state == "posted"
    balance = await service.deposit_balance(ctx["tenant_id"], ctx["deal_id"])
    assert balance == Decimal("20000.00")


async def test_a12_reclassification_report(ctx):
    session, service = ctx["session"], ctx["service"]
    before = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    pending = await service.record(
        _base(ctx, amount=Decimal("10000"), method="cash", contract_id="C-12",
              paid_at=date(2026, 12, 11))
    )
    await session.commit()
    mid = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    assert mid["income"] == before["income"]  # pending не попадает
    await service.reclassify(
        tenant_id=ctx["tenant_id"],
        payment_id=pending.payment_id,
        new_treatment="taxable_income",
        recognition_date=date(2026, 12, 12),
        basis="Чек ККТ",
        decided_by=ctx["actor_id"],
        reason="Подтверждено",
        kkt_document_ref="KKT-0012",
    )
    await session.commit()
    after = await TaxProjection(session).tax_summary(
        ctx["tenant_id"], date_from=date(2026, 1, 1), date_to=date(2026, 12, 31)
    )
    assert after["income"] == before["income"] + Decimal("10000.00")
    # история не переписана: обе квалификации на месте
    n = await _count(
        session,
        "SELECT COUNT(*) FROM app.payment_tax_assessments WHERE payment_id = CAST(:id AS uuid)",
        id=str(pending.payment_id),
    )
    assert n == 2


async def test_a7b_close_commission_twice(ctx):
    session, service = ctx["session"], ctx["service"]
    first = await service.close_commission(
        tenant_id=ctx["tenant_id"], deal_id=ctx["deal_id"], actor_id=ctx["actor_id"]
    )
    await session.commit()
    assert first["deal_stage"] == "COMPLETED"
    with pytest.raises(DomainInvariantError):
        await service.close_commission(
            tenant_id=ctx["tenant_id"], deal_id=ctx["deal_id"], actor_id=ctx["actor_id"]
        )
    await session.rollback()


async def test_vat_161_wired_into_assessment(ctx):
    session, service = ctx["session"], ctx["service"]
    res = await service.record(
        _base(
            ctx,
            amount=Decimal("50000"),
            payment_type="expense",
            direction="out",
            contract_id="GOV-1",
            vat_operation="purchase_from_government",
            vat_counterparty_is_government_lessor=True,
        )
    )
    await session.commit()
    treatment = (
        await session.execute(
            text(
                "SELECT tax_treatment FROM app.payment_tax_assessments "
                "WHERE payment_id = CAST(:id AS uuid) AND status = 'active'"
            ),
            {"id": str(res.payment_id)},
        )
    ).scalar()
    assert treatment == "agent_vat_161"


def test_payment_type_for_statement_row():
    from datetime import date as _date

    from backend.application.bank_statement_cycle import StatementTransaction, payment_type_for

    commission = StatementTransaction(
        number=1, operation_date=_date(2026, 12, 1), document_number="1",
        debit=Decimal("0"), credit=Decimal("5000"), purpose="Комиссия по договору №1",
        counterparty="ООО Ромашка", contract_number="1",
    )
    assert payment_type_for(commission) == "commission_income"
    transit = StatementTransaction(
        number=2, operation_date=_date(2026, 12, 1), document_number="2",
        debit=Decimal("0"), credit=Decimal("500000"), purpose="Оплата по договору №2182",
        counterparty="Покупатель", contract_number="2182",
    )
    assert payment_type_for(transit) == "principal_transit"
    out = StatementTransaction(
        number=3, operation_date=_date(2026, 12, 1), document_number="3",
        debit=Decimal("1000"), credit=Decimal("0"), purpose="Оплата поставщику по счёту 5",
        counterparty="Поставщик", contract_number="5",
    )
    assert payment_type_for(out) == "supplier_payment"


def test_vat_separate_model():
    svc = VATTreatmentService
    assert svc.classify(operation="agent_fee").kind == "agent_fee"
    assert svc.classify(operation="transit").kind == "none"  # без договора
    assert svc.classify(operation="transit", contract_basis="agency").kind == "transit"
    gov = svc.classify(operation="purchase_from_government", counterparty_is_government_lessor=True)
    assert gov.kind == "none"  # сам факт не делает ст. 161
    gov2 = svc.classify(
        operation="purchase_from_government", counterparty_is_government_lessor=True, contract_basis="D-1"
    )
    assert gov2.kind == "agent_161" and gov2.is_our_tax_obligation is True
