"""Our own side of a document: the ИП of the agency is never a client."""

from backend.application.tenant_identity import (
    OwnEntity,
    TenantIdentity,
    detect_our_participation,
    name_tokens,
    org_names_match,
    person_names_match,
)

IDENTITY = TenantIdentity(
    organizations=[
        OwnEntity(
            kind="organization",
            id="11111111-1111-1111-1111-111111111111",
            name="ИП Шульгина Ирина Юрьевна",
            inn="780612345678",
            ogrn="323780000012345",
        )
    ],
    people=[
        OwnEntity(
            kind="person",
            id="22222222-2222-2222-2222-222222222222",
            name="Шульгина Ирина Юрьевна",
        )
    ],
)


def test_initials_match_the_full_name_but_not_another_person():
    assert person_names_match("Шульгина И. Ю.", "Шульгина Ирина Юрьевна")
    assert person_names_match("ИП Шульгина И.Ю.", "Шульгина Ирина Юрьевна")
    assert not person_names_match("Шульгин И. Ю.", "Шульгина Ирина Юрьевна")
    assert not person_names_match("Шульгина А. Ю.", "Шульгина Ирина Юрьевна")


def test_legal_form_is_ignored_in_company_names():
    assert name_tokens("ИП «Шульгина И. Ю.»") == ["ШУЛЬГИНА", "И", "Ю"]
    assert org_names_match("ИП Шульгина И. Ю.", "ИП Шульгина Ирина Юрьевна")


def test_inn_wins_over_a_name():
    entity, basis = IDENTITY.match(name="Совсем другое имя", inn="780612345678")
    assert basis == "inn"
    assert entity.id.startswith("1111")


def test_unknown_party_is_not_ours():
    assert IDENTITY.match(name="Соколова Анна Сергеевна", inn="825384562752") is None


def test_our_ip_on_the_seller_side_is_our_participation_not_a_client():
    analysis = {
        "persons": [
            {"role": "seller", "full_name": "Шульгина И. Ю."},
            {"role": "buyer", "full_name": "Соколова Анна Сергеевна"},
        ],
        "organizations": [],
    }
    result = detect_our_participation(analysis, IDENTITY)
    assert result["present"] is True
    assert result["side"] == "SELLER"
    assert [p["name"] for p in result["participants"]] == ["Шульгина И. Ю."]
    assert [c["name"] for c in result["counterparties"]] == ["Соколова Анна Сергеевна"]
    assert analysis["persons"][0]["is_our"] is True
    assert "is_our" not in analysis["persons"][1]
    assert "на стороне продавца" in result["summary"]


def test_document_without_our_parties_says_so():
    result = detect_our_participation(
        {"persons": [{"role": "buyer", "full_name": "Соколова Анна Сергеевна"}]},
        IDENTITY,
    )
    assert result["present"] is False
    assert result["side"] == ""
    assert result["summary"] == "Наше участие в документе не найдено"


def test_our_ip_as_organisation_matches_the_person_enterprise():
    result = detect_our_participation(
        {"organizations": [{"role": "seller", "name": "ИП Шульгина И. Ю."}]},
        IDENTITY,
    )
    assert result["present"] is True
    assert result["participants"][0]["matched_by"] == "name"
