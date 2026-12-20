"""Текст документа из метаданных intake для проведения (платёжка/выписка).

Poll-путь хранит текст OCR-узла в ``metadata.ocr_result.normalized_document.raw_text``;
раньше helper его не видел, и разбор платёжного поручения по кнопке получал
пустую строку → PAYMENT_ORDER_AMOUNT_NOT_FOUND.
"""

from __future__ import annotations

from backend.api.routes.uploads import _statement_text


def test_statement_text_reads_nested_ocr_normalized_document():
    metadata = {
        "source": "ocr_poll",
        "ocr_result": {
            "status": "need_review",
            "normalized_document": {"raw_text": "ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № 171788 ..."},
        },
    }
    assert _statement_text(metadata) == "ПЛАТЕЖНОЕ ПОРУЧЕНИЕ № 171788 ..."


def test_statement_text_prefers_saved_statement_text():
    metadata = {
        "statement_text": "сохранённый текст",
        "ocr_result": {"normalized_document": {"raw_text": "другой"}},
    }
    assert _statement_text(metadata) == "сохранённый текст"
