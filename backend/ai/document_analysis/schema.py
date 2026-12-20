"""Structured contract for the document analysis stage.

Pipeline position::

    upload → OCR (Tesseract / OCR Node) → **analysis (this module)** → routing

The JSON produced here is the single artefact every downstream step consumes
(deal resolution, property card, client card, accounting posting), therefore
it is versioned and validated — never pass raw LLM output further on.
"""

from __future__ import annotations

from datetime import date as _date
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "doc-analysis/1.0"


class DocumentType(str, Enum):
    """Document types the pipeline can route. Mirrors the classifier + finer split."""

    DKP = "dkp"                          # договор купли-продажи
    LEASE = "lease"                      # договор аренды / найма
    CONTRACT = "contract"                # прочий договор (подряд, услуги)
    EGRN = "egrn"                        # выписка ЕГРН
    PASSPORT = "passport"
    POWER_OF_ATTORNEY = "power_of_attorney"
    ACT = "act"                          # акт приёма-передачи
    RECEIPT = "receipt"                  # расписка / квитанция
    INVOICE = "invoice"                  # счёт / УПД
    BANK_DOCUMENT = "bank_document"
    TAX_DOCUMENT = "tax_document"
    COMMUNICATION = "communication"
    COMMERCIAL_OFFER = "commercial_offer"
    UNKNOWN = "unknown"


#: Specific type → coarse family stored in ``documents.doc_type``.
FAMILY: dict[DocumentType, str] = {
    DocumentType.DKP: "contract",
    DocumentType.LEASE: "contract",
    DocumentType.CONTRACT: "contract",
    DocumentType.EGRN: "egrn",
    DocumentType.PASSPORT: "passport",
    DocumentType.POWER_OF_ATTORNEY: "power_of_attorney",
    DocumentType.ACT: "act",
    DocumentType.RECEIPT: "receipt",
    DocumentType.INVOICE: "bank_document",
    DocumentType.BANK_DOCUMENT: "bank_document",
    DocumentType.TAX_DOCUMENT: "tax_document",
    DocumentType.COMMUNICATION: "communication",
    DocumentType.COMMERCIAL_OFFER: "commercial_offer",
    DocumentType.UNKNOWN: "unknown",
}


class FieldSource(str, Enum):
    PATTERN = "pattern"      # deterministic regex over OCR text
    LLM = "llm"              # Qwen4 extraction
    MERGED = "merged"        # both agree


class Person(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str = ""                       # seller | buyer | representative | tenant | ...
    full_name: str = ""
    birth_date: _date | None = None
    inn: str = ""
    snils: str = ""
    passport_series: str = ""
    passport_number: str = ""
    passport_issued_by: str = ""
    passport_issue_date: _date | None = None
    passport_department_code: str = ""
    registration_address: str = ""
    phone: str = ""
    email: str = ""
    evidence: str = ""


class Organization(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str = ""
    name: str = ""
    inn: str = ""
    ogrn: str = ""
    kpp: str = ""
    address: str = ""
    bik: str = ""
    bank_account: str = ""
    evidence: str = ""


class Property(BaseModel):
    model_config = ConfigDict(extra="ignore")

    address: str = ""
    cadastral_number: str = ""
    area_sqm: Decimal | None = None
    purpose: str = ""                    # жилое | нежилое | земельный участок
    property_type: str = ""              # apartment | room | building | land | parking
    floor: str = ""
    share: str = ""
    encumbrances: list[str] = Field(default_factory=list)
    #: Характеристики, для которых нет отдельного поля: кадастровая стоимость,
    #: обременения, реквизиты права, для транспорта — VIN и ПТС. Допустимые ключи —
    #: backend/core/property_attributes.py; неизвестные сохраняются как есть.
    attributes: dict = Field(default_factory=dict)
    evidence: str = ""


class MoneyAmount(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str = ""                       # price | vat | deposit | remainder | penalty | rent
    amount: Decimal
    currency: str = "RUB"
    vat_included: bool | None = None
    evidence: str = ""


class Obligation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    party: str = ""                      # seller | buyer | ...
    kind: str = ""                       # payment | transfer | registration | other
    description: str = ""
    amount: Decimal | None = None
    deadline_days: int | None = None
    deadline_date: _date | None = None


class TaxNote(BaseModel):
    """A tax duty the document itself establishes (basis and quote)."""

    model_config = ConfigDict(extra="ignore")

    kind: str = ""                       # vat_agent | vat_seller | vat_exempt |
                                         # vat_zero | usn | ndfl | profit_tax |
                                         # property_tax | land_tax | transport_tax |
                                         # duty | other
    payer: str = ""                      # buyer | seller | tenant
    legal_basis: str = ""                # п. 3 ст. 161 НК РФ
    amount: Decimal | None = None
    quote: str = ""


class NextStep(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: str                          # match_deal | create_deal | update_property | ...
    target: str                          # deal | client | property | accounting | review
    required: bool = True
    reason: str = ""


class Routing(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intent: str = "manual_review"
    review_state: Literal["auto", "manual", "blocked"] = "manual"
    steps: list[NextStep] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = SCHEMA_VERSION
    analysis_mode: Literal["llm", "anchors_only"] = "llm"
    document_type: DocumentType = DocumentType.UNKNOWN
    document_family: str = "unknown"
    title: str = ""
    number: str = ""
    date: _date | None = None
    place: str = ""
    language: str = "ru"

    persons: list[Person] = Field(default_factory=list)
    organizations: list[Organization] = Field(default_factory=list)
    properties: list[Property] = Field(default_factory=list)
    amounts: list[MoneyAmount] = Field(default_factory=list)
    obligations: list[Obligation] = Field(default_factory=list)
    tax_notes: list[TaxNote] = Field(default_factory=list)
    key_dates: dict[str, _date] = Field(default_factory=dict)

    #: JSON-path → 0..1, e.g. ``"properties[0].cadastral_number": 0.98``.
    field_confidence: dict[str, float] = Field(default_factory=dict)
    overall_confidence: float = 0.0
    warnings: list[str] = Field(default_factory=list)
    needs_review: bool = True
    routing: Routing = Field(default_factory=Routing)

    text_chars: int = 0
    page_count: int = 0
    model: str = ""
    latency_ms: int = 0
    llm_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def to_json_dict(self) -> dict:
        return self.model_dump(mode="json")


class LLMPayload(BaseModel):
    """Shape the model is asked to return (before validation/merge)."""

    model_config = ConfigDict(extra="ignore")

    document_type: str = "unknown"
    title: str = ""
    number: str = ""
    date: str | None = None
    place: str = ""
    persons: list[dict] = Field(default_factory=list)
    organizations: list[dict] = Field(default_factory=list)
    properties: list[dict] = Field(default_factory=list)
    amounts: list[dict] = Field(default_factory=list)
    obligations: list[dict] = Field(default_factory=list)
    tax_notes: list[dict] = Field(default_factory=list)
    key_dates: dict[str, str] = Field(default_factory=dict)
    confidence: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
