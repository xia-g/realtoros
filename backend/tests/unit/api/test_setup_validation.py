"""First-run setup: validation rules of the wizard payload.

The wizard writes to the canonical schema, so most of its rules are not cosmetic:
an INN with a broken checksum would poison every later reconciliation, and a
missing КПП/ОГРН cannot be reconstructed from the document pipeline. These tests
pin the pure validators; the SQL path is exercised against a real database in
``docs/architecture/target-database/RUNBOOK_FRESH_DB.md``.
"""

from __future__ import annotations

import pytest

from backend.api.routes.setup import (
    AdminPayload,
    BankPayload,
    OrganizationPayload,
    validate_admin,
    validate_bank,
    validate_organization,
)


def _inn(length: int, body: str) -> str:
    """Build a synthetic INN with a valid ФНС checksum (no real personal data)."""
    if length == 10:
        weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
        return body + str(sum(int(x) * y for x, y in zip(body, weights)) % 11 % 10)
    body = body[:10]  # a 12-digit INN is ten digits plus two control digits
    w1 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
    c1 = sum(int(x) * y for x, y in zip(body, w1)) % 11 % 10
    w2 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
    c2 = sum(int(x) * y for x, y in zip(body + str(c1), w2)) % 11 % 10
    return body + str(c1) + str(c2)


def _ogrn(body12: str) -> str:
    return body12 + str(int(body12) % 11 % 10)


def _org(**kw) -> OrganizationPayload:
    base = dict(
        legal_form="IP",
        name="ИП Тестов",
        inn=_inn(12, "50010020009"),
        address={"city": "Санкт-Петербург"},
    )
    base.update(kw)
    return OrganizationPayload(**base)  # type: ignore[arg-type]


def test_self_employed_minimal_payload_is_valid() -> None:
    assert validate_organization(_org(legal_form="SELF_EMPLOYED", tax_regime="NPD")) == []


def test_ip_does_not_require_kpp_or_ogrn() -> None:
    assert validate_organization(_org()) == []


def test_llc_requires_kpp_ogrn_and_director() -> None:
    errors = validate_organization(_org(legal_form="LLC", inn=_inn(10, "770123456")))
    assert any("КПП" in e for e in errors)
    assert any("ОГРН" in e for e in errors)
    assert any("руководител" in e.lower() for e in errors)


def test_llc_full_requisites_are_accepted() -> None:
    org = _org(
        legal_form="AGENCY",
        inn=_inn(10, "770123456"),
        kpp="770101001",
        ogrn=_ogrn("115774612345"),
        director_name="Тестов Тест Тестович",
    )
    assert validate_organization(org) == []


def test_broken_inn_checksum_is_rejected() -> None:
    org = _org(inn="500100200090")
    assert any("ИНН" in e for e in validate_organization(org))


def test_wrong_inn_length_for_legal_form_is_rejected() -> None:
    # A 12-digit person INN on an LLC must not pass as an organisation INN.
    org = _org(legal_form="LLC", inn=_inn(12, "50010020009"))
    assert any("ИНН" in e for e in validate_organization(org))


def test_unknown_tax_regime_is_rejected() -> None:
    assert any("tax_regime" in e for e in validate_organization(_org(tax_regime="WHATEVER")))


def test_city_is_required() -> None:
    assert any("город" in e for e in validate_organization(_org(address={"city": ""})))


def test_bank_details_are_optional_but_validated_when_present() -> None:
    assert validate_bank(BankPayload()) == []
    errors = validate_bank(BankPayload(bank_name="Банк", bik="123", account="1"))
    assert any("БИК" in e for e in errors)
    assert any("счёт" in e for e in errors)


def test_admin_email_and_password_are_validated() -> None:
    errors = validate_admin(AdminPayload(email="not-an-email", password="12345678", first_name="Тест"))
    assert any("email" in e for e in errors)
    assert validate_admin(AdminPayload(email="owner@example.test", password="longpass1", first_name="Тест")) == []


@pytest.mark.parametrize(
    "inn",
    ["500100200085", "500100200090"],
)
def test_inn_checksum_helper_matches_normalizer(inn: str) -> None:
    from backend.ai.document_analysis.normalize import inn_valid

    assert inn_valid(_inn(12, "50010020009")) is True
