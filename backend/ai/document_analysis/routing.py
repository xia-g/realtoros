"""What happens after analysis: document type → concrete next steps.

The decision is a function of (document_type, overall_confidence, review flags)
so the upload endpoint, the CLI and tests all agree on the consequence of a
document. ``build_routing`` writes the resulting ``warnings``/``needs_review``
back onto the result, so ``overall_confidence`` must already be computed when
it is called.
"""

from __future__ import annotations

from .schema import AnalysisResult, DocumentType, NextStep, Routing

#: type → (intent, review_state, steps). ``$person``/``$org`` placeholders are
#: resolved to the first entity of that kind at build time.
_RULES: dict[DocumentType, tuple[str, str, list[tuple[str, str, str]]]] = {
    DocumentType.DKP: (
        "create_deal",
        "auto",
        [
            ("match_deal", "deal", "Найти сделку по номеру договора и кадастровому номеру"),
            ("create_deal", "deal", "Создать сделку, если совпадений нет"),
            ("update_client", "client", "Привязать покупателя и продавца к карточкам"),
            ("update_property", "property", "Обновить карточку объекта (адрес, кадастровый номер, площадь)"),
            ("attach_document", "deal", "Приложить договор к сделке"),
        ],
    ),
    DocumentType.LEASE: (
        "create_lease",
        "auto",
        [
            ("match_deal", "deal", "Найти договор аренды среди активных"),
            ("update_property", "property", "Привязать объект аренды"),
            ("create_accounting_schedule", "accounting", "Сформировать график арендных платежей"),
        ],
    ),
    DocumentType.CONTRACT: (
        "attach_contract",
        "auto",
        [
            ("match_deal", "deal", "Найти связанную сделку"),
            ("attach_document", "deal", "Приложить договор"),
        ],
    ),
    DocumentType.EGRN: (
        "update_property",
        "auto",
        [
            ("update_property", "property", "Обновить карточку объекта по выписке"),
            ("verify_ownership", "property", "Сверить правообладателя и обременения"),
        ],
    ),
    DocumentType.PASSPORT: (
        "identity_check",
        "manual",
        [
            ("update_client_identity", "client", "Обновить паспортные данные клиента"),
            ("verify_identity", "review", "Сверить с данными карточки клиента"),
        ],
    ),
    DocumentType.POWER_OF_ATTORNEY: (
        "verify_authority",
        "manual",
        [
            ("attach_document", "deal", "Приложить доверенность к сделке"),
            ("verify_representative", "review", "Проверить полномочия представителя"),
        ],
    ),
    DocumentType.ACT: (
        "confirm_transfer",
        "auto",
        [
            ("attach_document", "deal", "Приложить акт к сделке"),
            ("close_deal_stage", "deal", "Отметить передачу объекта"),
        ],
    ),
    DocumentType.RECEIPT: (
        "record_payment",
        "manual",
        [
            ("attach_document", "deal", "Приложить расписку/квитанцию"),
            ("create_accounting_posting", "accounting", "Отразить поступление денежных средств"),
        ],
    ),
    DocumentType.INVOICE: (
        "book_invoice",
        "auto",
        [
            ("match_counterparty", "client", "Определить контрагента по ИНН"),
            ("create_accounting_posting", "accounting", "Провести счёт/УПД"),
        ],
    ),
    DocumentType.BANK_DOCUMENT: (
        "book_payment",
        "auto",
        [
            ("match_counterparty", "client", "Определить плательщика/получателя"),
            ("create_accounting_posting", "accounting", "Провести банковский документ"),
        ],
    ),
    DocumentType.TAX_DOCUMENT: (
        "book_tax",
        "manual",
        [
            ("attach_document", "accounting", "Приложить налоговый документ"),
            ("create_accounting_posting", "accounting", "Отразить начисление/уплату"),
        ],
    ),
    DocumentType.COMMUNICATION: (
        "attach_to_context",
        "manual",
        [("attach_document", "deal", "Приложить переписку к сделке или клиенту")],
    ),
    DocumentType.COMMERCIAL_OFFER: (
        "attach_offer",
        "manual",
        [("attach_document", "property", "Приложить предложение к объекту")],
    ),
    DocumentType.UNKNOWN: (
        "manual_review",
        "blocked",
        [("manual_review", "review", "Тип документа не определён — проверить вручную")],
    ),
}


def build_routing(result: AnalysisResult, min_confidence: float) -> Routing:
    intent, review_state, raw_steps = _RULES[result.document_type]
    warnings = list(result.warnings)

    if result.overall_confidence < min_confidence and review_state != "blocked":
        if not any(w.startswith("overall_confidence") for w in warnings):
            warnings.append(
                f"overall_confidence {result.overall_confidence:.2f} ниже порога {min_confidence:.2f}"
            )
        review_state = "manual"
    if any("checksum" in w or "несовпад" in w for w in result.warnings):
        review_state = "manual"

    steps = [
        NextStep(action=action, target=target, reason=reason,
                 required=(i == 0 or review_state == "auto"))
        for i, (action, target, reason) in enumerate(raw_steps)
    ]
    steps.append(
        NextStep(
            action="manual_review" if review_state != "auto" else "record_analysis",
            target="review" if review_state != "auto" else "audit",
            required=review_state != "auto",
            reason="Ручная проверка результата анализа"
            if review_state != "auto"
            else "Сохранить результат анализа в аудит",
        )
    )
    if review_state == "blocked":
        steps = [s for s in steps if s.action in ("manual_review", "record_analysis")]

    result.warnings = warnings
    result.needs_review = review_state != "auto"
    return Routing(intent=intent, review_state=review_state, steps=steps)  # type: ignore[arg-type]
