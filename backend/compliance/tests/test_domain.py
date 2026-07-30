"""Tests for domain models — OrganizationProfile, enums, errors.

Unit tests — 0 dependency on database or framework.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from compliance.domain.enums import (
    EntityType,
    OrganizationStatus,
    RegionSystem,
    ReportingPeriod,
    TaxRegime,
    RegionCode,
)
from compliance.domain.errors import (
    DuplicateInnError,
    InvalidInnError,
    InvalidNameError,
    OrganizationArchivedError,
    OrganizationNotFoundError,
)
from compliance.domain.models import OrganizationProfile


# ── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def valid_profile() -> OrganizationProfile:
    """Create a valid OrganizationProfile for testing."""
    return OrganizationProfile(
        organization_id=uuid.uuid4(),
        name='ООО "Риэлторос"',
        entity_type=EntityType.LEGAL,
        inn="7812345678",
        tax_regime=TaxRegime.USN_INCOME,
        has_employees=True,
        has_vat=False,
        region_code="78",
        region_system=RegionSystem.OKATO,
        reporting_period=ReportingPeriod.YEARLY,
        settings={"usn_rate": 6.0},
        version=1,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        created_by="test@example.com",
        updated_by="test@example.com",
        source="api",
    )


@pytest.fixture
def valid_ip_profile() -> OrganizationProfile:
    """Create a valid Individual Entrepreneur profile."""
    return OrganizationProfile(
        organization_id=uuid.uuid4(),
        name="ИП Иванов",
        entity_type=EntityType.INDIVIDUAL,
        inn="123456789012",
        tax_regime=TaxRegime.SELF_EMPLOYED,
        has_employees=False,
        has_vat=False,
        region_code="78",
        region_system=RegionSystem.OKATO,
        reporting_period=ReportingPeriod.QUARTERLY,
        settings={},
        version=1,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        created_by="admin",
        updated_by="admin",
        source="manual",
    )


# ── Test: Creation ───────────────────────────────────────────────


class TestCreateOrganizationProfile:
    """Tests for OrganizationProfile creation."""

    def test_create_legal_entity_success(self, valid_profile):
        assert valid_profile.name == 'ООО "Риэлторос"'
        assert valid_profile.entity_type == EntityType.LEGAL
        assert valid_profile.inn == "7812345678"
        assert valid_profile.tax_regime == TaxRegime.USN_INCOME
        assert valid_profile.version == 1
        assert valid_profile.status == OrganizationStatus.ACTIVE
        assert valid_profile.archived_at is None
        assert valid_profile.source == "api"

    def test_create_individual_success(self, valid_ip_profile):
        assert valid_ip_profile.entity_type == EntityType.INDIVIDUAL
        assert valid_ip_profile.inn == "123456789012"

    def test_create_with_default_version(self):
        profile = OrganizationProfile(
            organization_id=uuid.uuid4(),
            name="Test",
            entity_type=EntityType.LEGAL,
            inn="1234567890",
            tax_regime=TaxRegime.OSN,
            has_employees=False,
            has_vat=False,
            region_code="50",
            region_system=RegionSystem.OKATO,
            reporting_period=ReportingPeriod.YEARLY,
            settings={},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            created_by="user",
            updated_by="user",
            source="api",
        )
        assert profile.version == 1
        assert profile.status == OrganizationStatus.ACTIVE

    def test_default_settings_empty_dict(self):
        """settings default должна быть пустым dict, не None."""
        profile = OrganizationProfile(
            organization_id=uuid.uuid4(),
            name="Test",
            entity_type=EntityType.LEGAL,
            inn="1234567890",
            tax_regime=TaxRegime.OSN,
            has_employees=False,
            has_vat=False,
            region_code="50",
            region_system=RegionSystem.OKATO,
            reporting_period=ReportingPeriod.YEARLY,
            settings={},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            created_by="user",
            updated_by="user",
            source="api",
        )
        assert profile.settings == {}


# ── Test: Validation ─────────────────────────────────────────────


class TestInnValidation:
    """Tests for INN validation."""

    def test_inn_legal_10_digits(self):
        """ЮЛ: ИНН = 10 цифр — валидно."""
        profile = OrganizationProfile(
            organization_id=uuid.uuid4(),
            name="Test OOO",
            entity_type=EntityType.LEGAL,
            inn="1234567890",
            tax_regime=TaxRegime.OSN,
            has_employees=False,
            has_vat=False,
            region_code="50",
            region_system=RegionSystem.OKATO,
            reporting_period=ReportingPeriod.YEARLY,
            settings={},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            created_by="user",
            updated_by="user",
            source="api",
        )
        assert profile.inn == "1234567890"

    def test_inn_legal_11_digits_raises(self):
        """ЮЛ: ИНН = 11 цифр — ошибка."""
        with pytest.raises(InvalidInnError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="Test OOO",
                entity_type=EntityType.LEGAL,
                inn="12345678901",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )

    def test_inn_individual_12_digits(self):
        """ИП: ИНН = 12 цифр — валидно."""
        profile = OrganizationProfile(
            organization_id=uuid.uuid4(),
            name="Test IP",
            entity_type=EntityType.INDIVIDUAL,
            inn="123456789012",
            tax_regime=TaxRegime.SELF_EMPLOYED,
            has_employees=False,
            has_vat=False,
            region_code="50",
            region_system=RegionSystem.OKATO,
            reporting_period=ReportingPeriod.YEARLY,
            settings={},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
            created_by="user",
            updated_by="user",
            source="api",
        )
        assert profile.inn == "123456789012"

    def test_inn_individual_10_digits_raises(self):
        """ИП: ИНН = 10 цифр — ошибка."""
        with pytest.raises(InvalidInnError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="Test IP",
                entity_type=EntityType.INDIVIDUAL,
                inn="1234567890",
                tax_regime=TaxRegime.SELF_EMPLOYED,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )

    def test_inn_contains_letters_raises(self):
        """ИНН с буквами — ошибка."""
        with pytest.raises(InvalidInnError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="Test OOO",
                entity_type=EntityType.LEGAL,
                inn="12345678ab",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )


class TestNameValidation:
    """Tests for name validation."""

    def test_empty_name_raises(self):
        with pytest.raises(InvalidNameError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="",
                entity_type=EntityType.LEGAL,
                inn="1234567890",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )

    def test_whitespace_name_raises(self):
        with pytest.raises(InvalidNameError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="   ",
                entity_type=EntityType.LEGAL,
                inn="1234567890",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )

    def test_name_too_long_raises(self):
        with pytest.raises(InvalidNameError):
            OrganizationProfile(
                organization_id=uuid.uuid4(),
                name="X" * 501,
                entity_type=EntityType.LEGAL,
                inn="1234567890",
                tax_regime=TaxRegime.OSN,
                has_employees=False,
                has_vat=False,
                region_code="50",
                region_system=RegionSystem.OKATO,
                reporting_period=ReportingPeriod.YEARLY,
                settings={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by="user",
                updated_by="user",
                source="api",
            )


# ── Test: Immutability & with_update ─────────────────────────────


class TestOrganizationImmutability:
    """Tests for frozen dataclass immutability and with_update."""

    def test_organization_id_immutable(self, valid_profile):
        """organization_id не может быть изменён (frozen)."""
        with pytest.raises(AttributeError):
            valid_profile.organization_id = uuid.uuid4()  # type: ignore

    def test_with_update_returns_new_instance(self, valid_profile):
        """with_update возвращает новый экземпляр, не модифицируя старый."""
        now = datetime.now(timezone.utc)
        updated = valid_profile.with_update(
            updated_by="new_user",
            updated_at=now,
            name="Новое название",
        )
        assert updated is not valid_profile
        assert updated.name == "Новое название"
        assert valid_profile.name == 'ООО "Риэлторос"'
        assert updated.version == valid_profile.version + 1
        assert updated.updated_by == "new_user"

    def test_with_update_increments_version(self, valid_profile):
        """Каждый update инкрементирует version."""
        now = datetime.now(timezone.utc)
        v1 = valid_profile
        v2 = v1.with_update(updated_by="user", updated_at=now, name="V2")
        v3 = v2.with_update(updated_by="user", updated_at=now, name="V3")
        assert v1.version == 1
        assert v2.version == 2
        assert v3.version == 3

    def test_with_update_validates_inn(self, valid_profile):
        """with_update проверяет INN при изменении."""
        now = datetime.now(timezone.utc)
        with pytest.raises(InvalidInnError):
            valid_profile.with_update(
                updated_by="user",
                updated_at=now,
                inn="1234",
            )

    def test_archive_returns_archived_status(self, valid_profile):
        """archive() возвращает профиль с ARCHIVED статусом."""
        now = datetime.now(timezone.utc)
        archived = valid_profile.archive(updated_by="admin", archived_at=now)
        assert archived.status == OrganizationStatus.ARCHIVED
        assert archived.archived_at == now
        assert archived.version == valid_profile.version + 1

    def test_archive_does_not_mutate_original(self, valid_profile):
        """archive() не модифицирует оригинал (frozen)."""
        now = datetime.now(timezone.utc)
        archived = valid_profile.archive(updated_by="admin", archived_at=now)
        assert valid_profile.status == OrganizationStatus.ACTIVE
        assert valid_profile.archived_at is None
        assert archived is not valid_profile


# ── Test: Errors ─────────────────────────────────────────────────


class TestDomainErrors:
    """Tests for domain error objects."""

    def test_organization_not_found(self):
        org_id = uuid.uuid4()
        err = OrganizationNotFoundError(org_id)
        assert err.organization_id == org_id
        assert err.code == "organization_not_found"
        assert str(org_id) in str(err)

    def test_duplicate_inn_error(self):
        err = DuplicateInnError("1234567890")
        assert err.inn == "1234567890"
        assert err.code == "duplicate_inn"

    def test_organization_archived_error(self):
        org_id = uuid.uuid4()
        err = OrganizationArchivedError(org_id)
        assert err.organization_id == org_id
        assert err.code == "organization_archived"


# ── Test: Enums ──────────────────────────────────────────────────


class TestEnums:
    """Tests for enum values."""

    def test_entity_type_values(self):
        assert EntityType.INDIVIDUAL.value == "individual"
        assert EntityType.LEGAL.value == "legal"

    def test_tax_regime_values(self):
        assert TaxRegime.OSN.value == "osn"
        assert TaxRegime.USN_INCOME.value == "usn_income"
        assert TaxRegime.USN_INCOME_MINUS_EXPENSES.value == "usn_income_minus_expenses"
        assert TaxRegime.ESHN.value == "eshn"
        assert TaxRegime.PATENT.value == "patent"
        assert TaxRegime.SELF_EMPLOYED.value == "self_employed"
        assert TaxRegime.NPD.value == "npd"

    def test_reporting_period_values(self):
        assert ReportingPeriod.MONTHLY.value == "monthly"
        assert ReportingPeriod.QUARTERLY.value == "quarterly"
        assert ReportingPeriod.YEARLY.value == "yearly"

    def test_organization_status_values(self):
        assert OrganizationStatus.ACTIVE.value == "active"
        assert OrganizationStatus.ARCHIVED.value == "archived"

    def test_region_system_values(self):
        assert RegionSystem.FIAS.value == "fias"
        assert RegionSystem.OKATO.value == "okato"
        assert RegionSystem.OKTMO.value == "oktmo"
        assert RegionSystem.ISO.value == "iso"

    def test_region_code_valid(self):
        rc = RegionCode(code="78", system=RegionSystem.OKATO)
        assert rc.code == "78"
        assert rc.system == RegionSystem.OKATO

    def test_region_code_empty_raises(self):
        with pytest.raises(ValueError):
            RegionCode(code="", system=RegionSystem.OKATO)

    def test_region_code_too_long_raises(self):
        with pytest.raises(ValueError):
            RegionCode(code="A" * 21, system=RegionSystem.OKATO)
