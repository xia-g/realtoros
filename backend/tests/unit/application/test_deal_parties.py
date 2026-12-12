"""Party extraction from a document analysis and document-type detection."""

from backend.ai.document_analysis.normalize import _detect_type
from backend.application.deal_parties import extract_parties


DKP_TEXT = """ДОГОВОР КУПЛИ-ПРОДАЖИ НЕЖИЛОГО ПОМЕЩЕНИЯ № 2182-НШИ
Санкт-Петербург 26 мая 2026 г.
Продавец: Санкт-Петербургское ГКУ «Имущество Санкт-Петербурга».
Покупатель: Соколова Анна Сергеевна, паспорт 3204 416140, выдан 12.03.2004.
Помещение принадлежит Продавцу на основании выписки из ЕГРН от 01.01.2026.
Право собственности подтверждается выпиской из Единого государственного реестра недвижимости.
"""

EGRN_TEXT = """ВЫПИСКА ИЗ ЕДИНОГО ГОСУДАРСТВЕННОГО РЕЕСТРА НЕДВИЖИМОСТИ
Кадастровый номер 78:07:0003009:1342
Правообладатель: Санкт-Петербургское ГКУ «Имущество Санкт-Петербурга».
"""

ACT_TEXT = """ПЕРЕДАТОЧНЫЙ АКТ
к Договору купли-продажи № 2182-НШИ от 26.05.2026
Продавец передал, а Покупатель принял помещение по адресу: наб. Петроградская, д. 18.
"""


def test_sale_contract_is_not_an_egrn_extract():
    assert _detect_type(DKP_TEXT.lower(), {}) == "dkp"


def test_register_extract_is_egrn():
    assert _detect_type(EGRN_TEXT.lower(), {}) == "egrn"


def test_transfer_act_is_act():
    assert _detect_type(ACT_TEXT.lower(), {}) == "act"


ANALYSIS = {
    "persons": [
        {
            "role": "buyer",
            "full_name": "Соколова Анна Сергеевна",
            "inn": "825384562752",
            "snils": "424-851-595 94",
            "passport_series": "3204",
            "passport_number": "416140",
            "birth_date": "1985-03-12",
        },
        {
            "role": "representative",
            "full_name": "Петровская Ольга Игоревна",
            "evidence": "представитель Продавца по доверенности",
        },
    ],
    "organizations": [
        {"role": "seller", "name": "ГКУ «Имущество Санкт-Петербурга»", "inn": "7827000000"},
        {"role": "other", "name": "Комитет имущественных отношений", "inn": "7827000001"},
    ],
}


def test_persons_and_organizations_are_all_extracted():
    parties = extract_parties(ANALYSIS)
    names = {party.name for party in parties}
    assert names == {
        "Соколова Анна Сергеевна",
        "Петровская Ольга Игоревна",
        "ГКУ «Имущество Санкт-Петербурга»",
        "Комитет имущественных отношений",
    }


def test_roles_split_name_and_passport_are_kept():
    parties = {party.name: party for party in extract_parties(ANALYSIS)}
    buyer = parties["Соколова Анна Сергеевна"]
    assert (buyer.role, buyer.kind) == ("BUYER", "person")
    assert (buyer.last_name, buyer.first_name, buyer.middle_name) == ("Соколова", "Анна", "Сергеевна")
    assert buyer.passport_series == "3204"
    assert buyer.snils == "424-851-595 94"
    seller = parties["ГКУ «Имущество Санкт-Петербурга»"]
    assert (seller.role, seller.kind) == ("SELLER", "org")


def test_representative_becomes_agent_of_the_side_it_represents():
    parties = {party.name: party for party in extract_parties(ANALYSIS)}
    assert parties["Петровская Ольга Игоревна"].role == "SELLER_AGENT"


def test_organisation_without_a_side_is_recorded_but_not_sided():
    parties = {party.name: party for party in extract_parties(ANALYSIS)}
    other = parties["Комитет имущественных отношений"]
    assert other.role == ""
    assert other.is_sided is False


def test_payload_drops_empty_fields_and_keeps_the_rest():
    parties = {party.name: party for party in extract_parties(ANALYSIS)}
    payload = parties["Комитет имущественных отношений"].payload()
    assert payload["inn"] == "7827000001"
    assert "phone" not in payload
