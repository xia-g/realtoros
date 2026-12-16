"""Семантическая реклассификация: выписка ЕГРН не должна считаться ДКП."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.enrichment.semantic_classifier import SemanticReclassifier  # noqa: E402

EGRN_TEXT = (
    "Номер кадастрового квартала: 78:07:0003009\n"
    "Кадастровый номер 78:07:0003009:1342\n"
    "Выписка из Единого государственного реестра недвижимости об основных "
    "характеристиках и зарегистрированных правах на объект недвижимости\n"
    "Вид зарегистрированного права: собственность\n"
    "Правообладатель: Санкт-Петербургское государственное казенное учреждение\n"
    "Документы-основания: договор купли-продажи № 2182-НШИ\n"
    "Дата государственной регистрации права: 27.03.2026\n"
)

DKP_TEXT = (
    "ДОГОВОР № 2182-НШИ купли-продажи нежилого помещения\n"
    "Предмет договора: Продавец передает, покупатель принимает объект\n"
    "Цена договора: 18 178 000 рублей\n"
    "Право собственности подтверждается выпиской из Единого государственного "
    "реестра недвижимости, правообладатель — Комитет.\n"
)


def test_egrn_extract_is_not_a_contract():
    """Выписка ЕГРН содержит «договор купли-продажи» как основание права."""
    result = SemanticReclassifier().classify(raw_text=EGRN_TEXT, ocr_type="contract", ocr_confidence=1.0)
    assert result.final_type == "property_doc"
    assert result.final_confidence >= 0.95


def test_contract_that_mentions_an_extract_stays_a_contract():
    result = SemanticReclassifier().classify(raw_text=DKP_TEXT, ocr_type="contract", ocr_confidence=1.0)
    assert result.final_type == "contract"


def test_act_stays_an_act():
    text = "АКТ приема-передачи к договору № 2182-НШИ. Объект передан, претензий нет."
    result = SemanticReclassifier().classify(raw_text=text, ocr_type="act", ocr_confidence=0.9)
    assert result.final_type == "act"
