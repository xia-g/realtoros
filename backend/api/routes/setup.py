"""First-run setup: create the agency, its requisites and the first administrator.

A freshly bootstrapped database contains only the platform tenant — no users, no
organization — so nobody can log in and the panel has nothing to show. This
module is the wizard the panel calls on the very first visit:

    GET  /api/v1/setup/status      → is the installation initialised?
    POST /api/v1/setup/initialize  → collect the agency's details and create it

The write path is deliberately narrow: it is public (no token can exist yet),
refuses to run once any user or organization exists, takes a transaction-scoped
advisory lock so two browsers cannot race, and opens a privileged connection to
the database because ``public.tenants`` is intentionally admin-only for the
runtime role (see ``backend/scripts/init_runtime_privileges.py``).

The privileged DSN comes from ``SETUP_ADMIN_DSN`` when set, otherwise it is built
from the ``DB_HOST``/``DB_PORT``/``DB_NAME``/``DB_USER``/``DB_PASS`` variables that
the deployment already carries.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

import asyncpg
import jwt
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.ai.document_analysis.normalize import inn_valid, ogrn_valid
from backend.config import settings

router = APIRouter(tags=["setup"])

LegalForm = Literal["IP", "LLC", "AGENCY", "SELF_EMPLOYED"]

LEGAL_FORMS: dict[str, dict[str, str]] = {
    "IP": {"label": "Индивидуальный предприниматель", "entity_type": "individual", "legal_form": "IP"},
    "LLC": {"label": "ООО", "entity_type": "legal", "legal_form": "LLC"},
    "AGENCY": {"label": "Агентство недвижимости (ООО)", "entity_type": "legal", "legal_form": "LLC"},
    "SELF_EMPLOYED": {"label": "Самозанятый", "entity_type": "individual", "legal_form": "SELF_EMPLOYED"},
}

#: API-facing regime → compliance.organization_profiles.tax_regime vocabulary.
TAX_REGIMES = ("USN_INCOME", "USN_INCOME_MINUS_EXPENSES", "OSN", "PATENT", "NPD", "SELF_EMPLOYED")
_PROFILE_TAX_REGIME = {
    "USN_INCOME": "usn_income",
    "USN_INCOME_MINUS_EXPENSES": "usn_income_minus_expenses",
    "OSN": "osn",
    "PATENT": "patent",
    "NPD": "npd",
    "SELF_EMPLOYED": "self_employed",
}

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-zА-Яа-я]{2,}$")
_KPP = re.compile(r"^\d{9}$")
_BIK = re.compile(r"^\d{9}$")
_ACCOUNT = re.compile(r"^\d{20}$")


class AddressPayload(BaseModel):
    country: str = "RU"
    postal_code: str = ""
    city: str = ""
    line: str = ""


class OrganizationPayload(BaseModel):
    legal_form: LegalForm
    name: str = Field(..., min_length=2, max_length=200, description="Короткое название агентства")
    legal_name: str = Field("", max_length=300, description="Полное юридическое название")
    inn: str = Field(..., min_length=10, max_length=12)
    kpp: str = ""
    ogrn: str = ""
    tax_regime: str = "USN_INCOME"
    address: AddressPayload = Field(default_factory=AddressPayload)
    phone: str = ""
    email: str = ""
    director_name: str = ""
    director_position: str = ""


class BankPayload(BaseModel):
    bank_name: str = ""
    bik: str = ""
    account: str = ""
    corr_account: str = ""


class AdminPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field("", max_length=100)
    phone: str = ""


class SetupRequest(BaseModel):
    organization: OrganizationPayload
    admin: AdminPayload
    bank: BankPayload = Field(default_factory=BankPayload)


class SetupStatus(BaseModel):
    initialized: bool
    users: int
    organizations: int
    requires: list[str]
    legal_forms: dict[str, str]
    tax_regimes: list[str]


def _admin_dsn() -> str:
    explicit = os.environ.get("SETUP_ADMIN_DSN", "").strip()
    if explicit:
        return explicit
    host = os.environ.get("DB_HOST", "127.0.0.1")
    port = os.environ.get("DB_PORT", "5432")
    name = os.environ.get("DB_NAME", "").strip()
    user = os.environ.get("DB_USER", "").strip()
    password = os.environ.get("DB_PASS", "")
    if not (name and user):
        raise HTTPException(
            status_code=500,
            detail={"code": "setup_dsn_missing", "message": "SETUP_ADMIN_DSN or DB_* variables are not configured"},
        )
    return f"postgresql://{quote(user)}:{quote(password)}@{host}:{port}/{quote(name)}"


def validate_organization(org: OrganizationPayload) -> list[str]:
    """Return human-readable problems with the agency requisites (empty = valid)."""
    errors: list[str] = []
    if org.tax_regime not in TAX_REGIMES:
        errors.append(f"tax_regime должен быть одним из {', '.join(TAX_REGIMES)}")
    digits = re.sub(r"\D", "", org.inn or "")
    expected_length = 12 if org.legal_form in ("IP", "SELF_EMPLOYED") else 10
    if len(digits) != expected_length:
        errors.append(
            f"ИНН для этой формы должен состоять из {expected_length} цифр (сейчас {len(digits)})"
        )
    elif not inn_valid(digits):
        errors.append("ИНН не проходит проверку контрольной суммы")
    if org.legal_form in ("LLC", "AGENCY"):
        if not _KPP.match(org.kpp or ""):
            errors.append("КПП обязателен для ООО: 9 цифр")
        if not ogrn_valid(org.ogrn or ""):
            errors.append("ОГРН обязателен для ООО: 13 цифр с верной контрольной цифрой")
        if not org.director_name.strip():
            errors.append("ФИО руководителя обязательно для ООО")
    if org.legal_form == "IP" and org.ogrn and not ogrn_valid(org.ogrn):
        errors.append("ОГРНИП должен состоять из 15 цифр с верной контрольной цифрой")
    if org.email and not _EMAIL.match(org.email):
        errors.append("email организации заполнен неверно")
    if not org.address.city.strip():
        errors.append("город обязателен")
    return errors


def validate_admin(admin: AdminPayload) -> list[str]:
    errors: list[str] = []
    if not _EMAIL.match(admin.email or ""):
        errors.append("email администратора заполнен неверно")
    if len(admin.password or "") < 8:
        errors.append("пароль должен содержать минимум 8 символов")
    if not admin.first_name.strip():
        errors.append("имя администратора обязательно")
    return errors


def validate_bank(bank: BankPayload) -> list[str]:
    errors: list[str] = []
    if not bank.bank_name and not bank.bik and not bank.account:
        return errors  # bank details are optional at setup
    if not bank.bank_name.strip():
        errors.append("название банка обязательно, если заполнены реквизиты")
    if not _BIK.match(bank.bik or ""):
        errors.append("БИК должен состоять из 9 цифр")
    if not _ACCOUNT.match(bank.account or ""):
        errors.append("расчётный счёт должен состоять из 20 цифр")
    return errors


def _legal_address(org: OrganizationPayload) -> str:
    parts = [org.address.postal_code, org.address.city, org.address.line]
    return ", ".join(p for p in parts if p and p.strip())


async def _counts(conn: asyncpg.Connection) -> tuple[int, int]:
    users = await conn.fetchval("SELECT count(*) FROM public.users")
    orgs = await conn.fetchval("SELECT count(*) FROM app.organizations")
    return int(users or 0), int(orgs or 0)


@router.get("/status", response_model=SetupStatus)
async def setup_status() -> SetupStatus:
    """Whether the installation still needs its first-run wizard."""
    conn = await asyncpg.connect(_admin_dsn())
    try:
        users, orgs = await _counts(conn)
    finally:
        await conn.close()
    return SetupStatus(
        initialized=(users > 0 and orgs > 0),
        users=users,
        organizations=orgs,
        requires=["organization.legal_form", "organization.inn", "organization.name", "admin.email", "admin.password"],
        legal_forms={key: value["label"] for key, value in LEGAL_FORMS.items()},
        tax_regimes=list(TAX_REGIMES),
    )


@router.post("/initialize")
async def setup_initialize(body: SetupRequest) -> dict:
    """Create the agency, the first administrator and the audit trail atomically."""
    errors = (
        validate_organization(body.organization)
        + validate_admin(body.admin)
        + validate_bank(body.bank)
    )
    if errors:
        raise HTTPException(status_code=422, detail={"code": "invalid_setup", "errors": errors})

    org = body.organization
    form = LEGAL_FORMS[org.legal_form]
    tenant_id = uuid4()
    user_id = uuid4()
    company_id = uuid4()
    password_hash = hashlib.sha256(body.admin.password.encode()).hexdigest()
    legal_address = _legal_address(org)
    address_json = {
        "country": org.address.country or "RU",
        "postal_code": org.address.postal_code,
        "city": org.address.city,
        "line": org.address.line,
    }

    conn = await asyncpg.connect(_admin_dsn())
    try:
        async with conn.transaction():
            # Serialise concurrent wizards: the second one sees the first one's rows.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('realtoros.first_run_setup'))")
            users, orgs = await _counts(conn)
            if users > 0 or orgs > 0:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "already_initialized",
                        "message": "Установка уже инициализирована: первичную настройку можно пройти только один раз",
                    },
                )

            # The audit triggers require an actor before any tenant-scoped row is
            # written; the wizard's actor is the administrator it is creating.
            await conn.execute(
                "SELECT app.bind_session($1, $2, 'USER')", tenant_id, user_id
            )
            await conn.execute(
                """INSERT INTO public.users
                       (user_id, email, phone, first_name, last_name, is_active, is_verified)
                   VALUES ($1, $2, $3, $4, $5, true, true)""",
                user_id,
                body.admin.email,
                body.admin.phone or None,
                body.admin.first_name,
                body.admin.last_name or None,
            )
            await conn.execute(
                """INSERT INTO public.user_credentials (user_id, password_hash, password_salt)
                   VALUES ($1, $2, 'setup')""",
                user_id,
                password_hash,
            )
            # A sole trader owns the tenant directly; an LLC/agency tenant is
            # owned by the platform (ck_tenants_owner_only_for_independent).
            tenant_type = "INDEPENDENT_REALTOR" if org.legal_form in ("IP", "SELF_EMPLOYED") else "AGENCY"
            await conn.execute(
                """INSERT INTO public.tenants (tenant_id, name, tenant_type, status, owner_user_id)
                   VALUES ($1, $2, $3, 'ACTIVE', $4)""",
                tenant_id,
                org.name,
                tenant_type,
                user_id if tenant_type == "INDEPENDENT_REALTOR" else None,
            )
            await conn.execute(
                """INSERT INTO app.organizations
                       (organization_id, tenant_id, name, legal_name, inn, kpp, ogrn,
                        legal_form, tax_regime_type, legal_address, is_active, created_by)
                   VALUES ($1, $1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, true, $10)""",
                tenant_id,
                org.name,
                org.legal_name or org.name,
                org.inn,
                org.kpp or None,
                org.ogrn or None,
                form["legal_form"],
                org.tax_regime,
                json.dumps(address_json, ensure_ascii=False),
                user_id,
            )
            await conn.execute(
                """INSERT INTO public.organization_members (organization_id, user_id, role_code, status, source)
                   VALUES ($1, $2, 'admin', 'active', 'setup')""",
                tenant_id,
                user_id,
            )
            await conn.execute(
                """INSERT INTO app.memberships (organization_id, user_id, tenant_id, role)
                   VALUES ($1, $2, $1, 'ADMIN')""",
                tenant_id,
                user_id,
            )
            await conn.execute(
                """INSERT INTO compliance.organization_profiles
                       (organization_id, name, entity_type, inn, tax_regime, has_employees,
                        has_vat, region_code, source)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'setup')""",
                tenant_id,
                org.legal_name or org.name,
                form["entity_type"],
                org.inn,
                _PROFILE_TAX_REGIME[org.tax_regime],
                org.legal_form != "SELF_EMPLOYED",
                org.tax_regime == "OSN",
                (org.kpp[:2] if org.kpp else ""),
            )
            await conn.execute(
                """INSERT INTO public.companies
                       (id, name, inn, kpp, ogrn, legal_address, actual_address,
                        bank_name, bank_bik, bank_account, phone, email,
                        ceo_name, ceo_position, tax_regime, is_active)
                   VALUES ($1, $2, $3, $4, $5, $6, $6, $7, $8, $9, $10, $11, $12, $13, $14, true)""",
                company_id,
                org.legal_name or org.name,
                org.inn,
                org.kpp or "",  # public.companies.kpp/ogrn are NOT NULL; ИП has none
                org.ogrn or "",
                legal_address,
                body.bank.bank_name or "",  # public.companies has NOT NULL on all card fields
                body.bank.bik or "",
                body.bank.account or "",
                org.phone or "",
                org.email or "",
                org.director_name or "",
                org.director_position or "",
                org.tax_regime,
            )
            # A tenant without a company mapping fails closed on every accounting
            # scoped endpoint (uploads answer 403 ACCOUNTING_TENANT_UNMAPPED), so the
            # wizard binds the company it just created to the organization.
            await conn.execute(
                """INSERT INTO compliance.company_organization_mapping
                       (id, organization_id, company_id, is_default, status, created_by)
                   VALUES (gen_random_uuid(), $1, $2, true, 'active', 'setup')""",
                tenant_id,
                company_id,
            )
    except HTTPException:
        raise
    except asyncpg.UniqueViolationError as exc:  # a race that slipped past the lock
        raise HTTPException(status_code=409, detail={"code": "already_initialized", "message": str(exc)}) from exc
    finally:
        await conn.close()

    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "email": body.admin.email,
            "role": "admin",
            "tid": str(tenant_id),
            "iat": now,
            "exp": exp,
        },
        settings.SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    return {
        "initialized": True,
        "tenant_id": str(tenant_id),
        "organization_id": str(tenant_id),
        "company_id": str(company_id),
        "user_id": str(user_id),
        "token": token,
        "expires_at": exp.isoformat(),
        "user": {
            "id": str(user_id),
            "email": body.admin.email,
            "full_name": " ".join(p for p in (body.admin.first_name, body.admin.last_name) if p),
            "role": "admin",
        },
    }
