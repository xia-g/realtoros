"""Правила контура и анализ операций (минизадачи разбора)."""

from __future__ import annotations

from backend.application.operation_review import (
    CONTOUR_GREY,
    CONTOUR_WHITE,
    QUESTION_CONTOUR,
    QUESTION_LINK_DEAL,
    SOURCE_BANK_STATEMENT,
    SOURCE_PAYMENT_ORDER,
    SOURCE_RECEIPT,
    STATUS_NEEDS_REVIEW,
    STATUS_PENDING_QUESTION,
    STATUS_RESOLVED,
    build_analysis,
    decide_contour,
    party_kind,
)


def test_bank_statement_is_always_white_by_rule() -> None:
    decision = decide_contour(SOURCE_BANK_STATEMENT)
    assert decision.contour == CONTOUR_WHITE
    assert decision.source == "rule"
    assert decision.question_code is None


def test_payment_order_from_individual_asks_contour() -> None:
    decision = decide_contour(
        SOURCE_PAYMENT_ORDER,
        payer="Иванов Иван Иванович",
        recipient="ООО «Пример»",
    )
    assert decision.contour is None
    assert decision.question_code == QUESTION_CONTOUR
    assert decision.source is None


def test_payment_order_from_organization_is_white() -> None:
    decision = decide_contour(
        SOURCE_PAYMENT_ORDER,
        payer="ООО «Ромашка»",
        recipient="ИП Петров",
    )
    assert decision.contour == CONTOUR_WHITE
    assert decision.source == "rule"


def test_receipt_from_individual_asks_contour() -> None:
    decision = decide_contour(SOURCE_RECEIPT, payer="Петров П.П.")
    assert decision.contour is None
    assert decision.question_code == QUESTION_CONTOUR


def test_party_kind_detection() -> None:
    assert party_kind("ООО «Альфа»") == "organization"
    assert party_kind("АО Тест-Банк") == "organization"
    assert party_kind("ГБУ Центр") == "organization"
    assert party_kind("Сидорова Анна") == "individual"
    assert party_kind("") == "unknown"


def test_analysis_marks_incoming_without_deal_as_needing_deal() -> None:
    decision = decide_contour(SOURCE_BANK_STATEMENT)
    incoming = build_analysis(
        counterparty="ООО «Ромашка»",
        direction="in",
        payment_type="deal_payment",
        deal_id=None,
        contract_number="12-КП",
        contour_decision=decision,
    )
    assert incoming["deal_related"] is True
    assert incoming["needs_deal"] is True
    assert incoming["contour_rule"] == "organization_bank"

    outgoing = build_analysis(
        counterparty="Иванов Иван",
        direction="out",
        payment_type="supplier_payment",
        deal_id="deal-1",
        contract_number=None,
        contour_decision=decide_contour(
            SOURCE_PAYMENT_ORDER, payer="Иванов Иван", recipient="ООО «Ромашка»"
        ),
    )
    assert outgoing["counterparty_kind"] == "individual"
    assert outgoing["needs_deal"] is False
    assert outgoing["contour_rule"] == "needs_user"


def test_status_constants_are_distinct() -> None:
    assert {STATUS_NEEDS_REVIEW, STATUS_PENDING_QUESTION, STATUS_RESOLVED} == {
        "needs_review",
        "pending_question",
        "resolved",
    }
    assert QUESTION_LINK_DEAL != QUESTION_CONTOUR
    assert CONTOUR_WHITE != CONTOUR_GREY
