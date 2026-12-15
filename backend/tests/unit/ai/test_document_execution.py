"""Подписанный ДКП и акт — это факт, а не будущие события календаря."""

from __future__ import annotations

from backend.ai.document_analysis.execution import detect_execution, is_already_done
from backend.application.document_obligations import build_entries

ACT_TEXT = (
    "АКТ приема-передачи нежилого помещения к договору № 2182-НШИ. "
    "Настоящий акт подписан сторонами электронной подписью. "
    "Передача объекта состоялась, претензий стороны не имеют."
)

DKP_TEXT = (
    "ДОГОВОР купли-продажи нежилого помещения. Продавец передает, покупатель принимает объект. "
    "Договор подписан усиленной квалифицированной электронной подписью."
)


def test_act_proves_transfer_and_signature():
    execution = detect_execution(ACT_TEXT, {"document_type": "act"})
    assert execution["transfer_completed"] is True
    assert execution["contract_signed"] is True
    assert execution["needs_confirmation"] is False
    assert execution["evidence"]


def test_contract_without_signature_block_asks_the_operator():
    execution = detect_execution("Договор купли-продажи помещения", {"document_type": "dkp"})
    assert execution["contract_signed"] is None
    assert execution["needs_confirmation"] is True


def test_signed_contract_skips_the_signing_event():
    analysis = {
        "document_type": "dkp",
        "date": "2026-05-26",
        "key_dates": {"signing": "2026-05-26", "final_payment": "2026-06-25"},
        "obligations": [
            {"kind": "payment", "description": "Оплатить остаток", "deadline_days": 30}
        ],
        "execution": detect_execution(DKP_TEXT, {"document_type": "dkp"}),
    }
    entries = build_entries(analysis, with_obligations=True, with_calendar=True)
    titles = [e["title"] for e in entries]
    assert not any("подписан" in t.lower() for t in titles), titles
    assert any("оплат" in t.lower() for t in titles), titles


def test_signed_act_skips_the_transfer_entries():
    analysis = {
        "document_type": "act",
        "date": "2026-05-26",
        "key_dates": {"transfer": "2026-05-31"},
        "obligations": [
            {"kind": "transfer", "description": "Передать объект по акту", "deadline_days": 5},
            {"kind": "registration", "description": "Подать на регистрацию", "deadline_days": 10},
        ],
        "execution": detect_execution(ACT_TEXT, {"document_type": "act"}),
    }
    entries = build_entries(analysis, with_obligations=True, with_calendar=True)
    titles = [e["title"] for e in entries]
    assert not any("передач" in t.lower() for t in titles), titles
    assert any("регистрац" in t.lower() for t in titles), titles


def test_already_done_only_for_confirmed_signature():
    assert is_already_done("deal_event", "Подписание договора", {"contract_signed": True}) is True
    assert is_already_done("deal_event", "Подписание договора", {"contract_signed": None}) is False
    assert is_already_done("transfer", "Передача объекта по акту", {"transfer_completed": True}) is True
    assert is_already_done("transfer", "Передача объекта по акту", {"transfer_completed": False}) is False


def test_acceptance_named_only_in_the_description_is_retired():
    """The analysis often puts «Принять объект» into ``description`` (kind other)."""
    execution = {"contract_signed": True, "transfer_completed": True}
    assert is_already_done("other", "Принять объект по акту", execution) is True
    assert is_already_done("other", "Приём-передача объекта", execution) is True
    assert is_already_done("other", "Осмотр объекта и приёмка", execution) is True
    # Долг об оплате не снимается словом «акт» в заголовке.
    assert is_already_done("payment", "Оплата по акту сверки", execution) is False
    assert is_already_done("other", "Подготовить акт сверки расчётов", execution) is False


def test_template_phrase_does_not_prove_signature():
    # «договор подписан сторонами» — будущий факт в шаблоне, не доказательство;
    # одиночное «подписан» тоже не доказательство. Подпись считается доказанной
    # только маркерами ЭЦП и реквизитами собственноручных подписей.
    text = "3. Договор вступает в силу с момента подписания."
    out = detect_execution(text, {"document_type": "dkp"})
    assert out["contract_signed"] is None
    assert out["needs_confirmation"] is True
    assert out["source"] == "none"

def test_wet_signature_block_proves_signature():
    # Раздел собственноручных подписей — доказательство подписанного документа.
    text = "10. Реквизиты сторон\nПодпись продавца ___________  Подпись покупателя ___________"
    out = detect_execution(text, {"document_type": "dkp"})
    assert out["contract_signed"] is True
    assert out["source"] == "text"

def test_ecp_markers_still_prove_signature():
    out = detect_execution("Договор подписан электронной подписью.", {"document_type": "dkp"})
    assert out["contract_signed"] is True
    assert out["source"] == "text"


# ── OCR приходит с переводом строки после каждого слова ───────────────────────
# Наш ДКП 2182-НШИ в базе лежит именно так; без нормализации пробелов ни один
# многословный маркер не совпадал, и подписанный договор выглядел неподписанным.

DKP_OCR_TAIL = (
    "27.\nдоговор\nподписан\nквалифицированными\nэлектронными\nподписями:\n"
    "от\nпродавца:\nначальник\nотдела\nподготовки\nторгов\n"
)


def test_ocr_newlines_still_prove_the_signature():
    out = detect_execution(DKP_OCR_TAIL, {"document_type": "dkp"})
    assert out["contract_signed"] is True
    assert out["source"] == "text"
    assert "подписями" in out["evidence"]
    # Договор подписан, но передачу объекта он не доказывает — её подтверждает акт.
    assert out["transfer_completed"] is None


def test_qualified_electronic_signature_wording_is_recognized():
    text = "Договор подписан квалифицированными электронными подписями: от продавца Иванов И.И."
    assert detect_execution(text, {"document_type": "dkp"})["contract_signed"] is True


def test_amendments_clause_does_not_prove_the_signature():
    # «изменения действительны, если совершены в электронной форме и подписаны
    # сторонами с использованием квалифицированной электронной подписи» — условие
    # о будущих изменениях, а не доказательство подписи.
    text = (
        "8.3.\nизменения\nдействительны,\nесли\nони\nсовершены\nв\nэлектронной\nформе\n"
        "и\nподписаны\nсторонами\nс\nиспользованием\nквалифицированной\nэлектронной\nподписи."
    )
    out = detect_execution(text, {"document_type": "dkp"})
    assert out["contract_signed"] is None
    assert out["needs_confirmation"] is True
    assert out["source"] == "none"


def test_transfer_phrases_survive_ocr_newlines():
    text = "Акт\nприема-передачи\nк\nдоговору.\nобъект\nпередан,\nпретензий\nне\nимеет."
    out = detect_execution(text, {"document_type": "act"})
    assert out["transfer_completed"] is True
    assert out["contract_signed"] is True
    assert out["evidence"]
