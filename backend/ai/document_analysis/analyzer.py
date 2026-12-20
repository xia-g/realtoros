"""Document analysis stage: OCR text → validated, routable JSON.

Two layers cooperate:

* deterministic (:mod:`.normalize`) — repairs Tesseract output and extracts
  identifiers with official checksums;
* generative (Qwen4 through :class:`~backend.ai.providers.qwen.QwenProvider`) —
  reads meaning: roles, document type, obligations, addresses in free form.

Merge policy: a checksum-valid deterministic identifier (ИНН, ОГРН, СНИЛС,
cadastral number, passport) always wins over the model.  Free-form fields are
different: when the anchor and the model disagree, a confident model answer
(>= :data:`CONFIDENT_MODEL_WINS`) is kept, otherwise the anchor is kept.  Every
disagreement is recorded as a warning and lowers the field confidence — it is
never resolved silently.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from backend.ai.llm_params import LLMCallParams, get_llm_params
from backend.ai.providers.qwen import QwenProvider, QwenUnavailable, parse_json_content
from backend.config import settings
from backend.core.logging import get_logger

from .normalize import (
    cadastral_valid,
    clean_text_value,
    extract_anchors,
    inn_valid,
    ogrn_valid,
    parse_amount,
    parse_date,
    refold_lines,
    snils_valid,
)
from .obligations import extract_key_dates, extract_obligations
from .prompt import SYSTEM_PROMPT, build_user_prompt, truncate_for_model
from .routing import build_routing
from .schema import (
    FAMILY,
    AnalysisResult,
    DocumentType,
    MoneyAmount,
    Obligation,
    Organization,
    Person,
    Property,
    TaxNote,
)

logger = get_logger("integration")

_VALID_TYPES = {t.value for t in DocumentType}

#: (field key, weight) — overall confidence is the weighted mean over present keys.
_KEY_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("document_type", 0.15),
    ("number", 0.10),
    ("date", 0.05),
    ("persons", 0.20),
    ("organizations", 0.10),
    ("properties", 0.20),
    ("amounts", 0.20),
)


#: A model answer replaces a disagreeing anchor only when the model states at
#: least this confidence for that field.  Kept in one place so type, scalar,
#: date and amount merges all follow the same rule.
CONFIDENT_MODEL_WINS = 0.75

#: Dev dump folder for raw model answers — git-ignored (see .gitignore).
RAW_ANSWER_DIR = Path("storage") / "doc_analysis_raw"


def _params_from_task_config(task_config) -> LLMCallParams:
    """Call profile from the per-task admin settings (registry) instead of env."""
    base = get_llm_params("doc_analysis")
    return LLMCallParams(
        max_tokens=task_config.max_tokens,
        temperature=task_config.temperature,
        enable_thinking=base.enable_thinking,
        timeout_s=float(task_config.timeout_s),
    )


def _raw_answers_enabled() -> bool:
    flag = settings.DOC_ANALYSIS_SAVE_RAW
    return settings.APP_DEBUG if flag is None else flag


def _save_raw_answer(content: str, *, filename: str, model: str, prompt: str, meta: dict) -> None:
    """Dev aid: keep the model's raw answer on disk for debugging.

    Never affects the analysis and never fails the stage; the folder is
    ``storage/doc_analysis_raw/``, which is excluded from git.
    """
    if not content or not _raw_answers_enabled():
        return
    try:
        RAW_ANSWER_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        safe_name = re.sub(r"[^\w.-]+", "_", filename or "document")[:60]
        path = RAW_ANSWER_DIR / f"{stamp}_{safe_name}.json"
        path.write_text(
            json.dumps(
                {
                    "model": model,
                    "filename": filename,
                    "meta": meta,
                    "prompt": prompt,
                    "raw_answer": content,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError as e:
        logger.warning("doc_analysis_raw_save_failed", error=str(e)[:200])


class DocumentAnalyzer:
    def __init__(
        self,
        provider: QwenProvider | None = None,
        enabled: bool | None = None,
        task_config=None,
    ):
        self._provider = provider
        self._task_config = task_config
        if enabled is None and task_config is not None:
            enabled = task_config.enabled
        self._enabled = settings.DOC_ANALYSIS_ENABLED if enabled is None else enabled
        self._params = _params_from_task_config(task_config) if task_config is not None else None

    @property
    def provider(self) -> QwenProvider:
        if self._provider is None:
            if self._task_config is not None:
                from backend.ai.task_config import build_provider

                self._provider = build_provider(self._task_config)
            else:
                self._provider = QwenProvider()
        return self._provider

    async def analyze(
        self,
        text: str,
        *,
        filename: str = "",
        ocr_entities: dict | None = None,
        page_count: int = 0,
        doc_type_hint: str = "",
        prompt_override: str | None = None,
    ) -> AnalysisResult:
        started = time.monotonic()
        folded = refold_lines(text or "")
        anchors = extract_anchors(folded)
        if ocr_entities:
            anchors = _merge_ocr_entities(anchors, ocr_entities)

        warnings: list[str] = []
        llm_payload: dict | None = None
        model_name = ""
        mode = "anchors_only"
        llm_meta: dict = {}

        if self._enabled:
            params = self._params or get_llm_params("doc_analysis")
            prepared, truncated = truncate_for_model(folded)
            if truncated:
                warnings.append("text_truncated_for_model")
            try:
                if prompt_override is not None:
                    # OCR sandbox (``backend.api.routes.ocr_lab``) supplies the
                    # whole user message: use it verbatim instead of the standard
                    # template. ``SYSTEM_PROMPT`` is still sent as the system
                    # message, so the override only replaces the user turn.
                    prompt = prompt_override
                else:
                    prompt = build_user_prompt(
                        prepared,
                        anchors=anchors,
                        filename=filename,
                        doc_type_hint=doc_type_hint,
                        page_count=page_count,
                    )
                llm_payload = await asyncio.wait_for(
                    self.provider.chat_json(
                        prompt,
                        SYSTEM_PROMPT,
                        timeout=params.timeout_s,
                        **params.as_kwargs(),
                    ),
                    timeout=params.timeout_s,
                )
                _save_raw_answer(
                    getattr(self.provider, "last_raw_answer", ""),
                    filename=filename,
                    model=getattr(self.provider, "model_name", ""),
                    prompt=prompt,
                    meta=getattr(self.provider, "last_raw_meta", {}) or {},
                )
                llm_meta = dict(getattr(self.provider, "last_raw_meta", {}) or {})
                mode = "llm"
                model_name = self.provider.model_name
            except asyncio.TimeoutError:
                warnings.append("llm_timeout")
                logger.warning("doc_analysis_llm_timeout")
            except (QwenUnavailable, Exception) as e:  # noqa: BLE001 — degrade, never fail intake
                warnings.append(f"llm_unavailable: {type(e).__name__}")
                logger.warning("doc_analysis_llm_unavailable", error=str(e)[:300])
        else:
            warnings.append("llm_disabled")

        result = self._merge(anchors, llm_payload or {}, warnings)
        # A signatory acting for an organisation ("в лице заместителя директора
        # Учреждения", "действующего на основании") is not the party: the model
        # labels him seller/buyer because his name follows the organisation's.
        # The evidence quote alone does not carry the phrase, so look at the text.
        if mode == "llm":
            for person in result.persons:
                if person.role in ("buyer", "seller") and _signs_for_organisation(folded, person.full_name):
                    person.role = "representative"  # type: ignore[assignment]
        result.analysis_mode = mode  # type: ignore[assignment]
        result.model = model_name
        result.language = "ru"
        result.text_chars = len(folded)
        result.page_count = page_count
        # Confidence must exist before routing: build_routing compares it with the
        # threshold. Computing it later made every document look like 0.00 and
        # forced review_state="manual" with a bogus warning.
        result.overall_confidence = _overall_confidence(result)
        result.routing = build_routing(result, settings.DOC_ANALYSIS_MIN_CONFIDENCE)
        if mode != "llm":
            # Without the semantic layer a human must confirm the result.
            result.routing.review_state = "manual"  # type: ignore[assignment]
            for step in result.routing.steps:
                step.required = step.action == "manual_review"
        result.needs_review = result.routing.review_state != "auto"
        if result.needs_review and "manual_review_required" not in result.warnings:
            result.warnings.append("manual_review_required")
        result.latency_ms = int((time.monotonic() - started) * 1000)
        if mode == "llm":
            result.llm_ms = int(llm_meta.get("latency_ms") or 0)
            result.prompt_tokens = int(llm_meta.get("prompt_tokens") or 0)
            result.completion_tokens = int(llm_meta.get("completion_tokens") or 0)
            result.total_tokens = int(llm_meta.get("total_tokens") or 0)
        return result

    # ── merge ────────────────────────────────────────────────────

    def _merge(self, anchors: dict, llm: dict, warnings: list[str]) -> AnalysisResult:
        confidence: dict[str, float] = {}

        doc_type = self._merge_type(anchors, llm, confidence, warnings)
        result = AnalysisResult(
            document_type=doc_type,
            document_family=FAMILY[doc_type],
            title=clean_text_value(llm.get("title") or "")[:200],
            number=self._merge_scalar(
                anchors.get("number"),
                llm.get("number"),
                "number",
                confidence,
                warnings,
                llm_conf=_field_llm_conf(llm, "number"),
            ),
            date=self._merge_date(
                anchors.get("dates") or [],
                llm.get("date"),
                confidence,
                warnings,
                llm_conf=_field_llm_conf(llm, "date"),
            ),
            place=clean_text_value(llm.get("place") or "")[:120],
            warnings=warnings,
        )

        result.persons = _build_persons(llm.get("persons") or [], anchors, confidence, warnings)
        result.organizations = _build_organizations(llm.get("organizations") or [], anchors, confidence, warnings)
        result.properties = _build_properties(llm.get("properties") or [], anchors, confidence, warnings)
        result.amounts = _build_amounts(
            llm.get("amounts") or [],
            anchors,
            confidence,
            warnings,
            llm_confidence=llm.get("confidence") or {},
        )
        result.obligations = _build_obligations(llm.get("obligations") or [])
        result.tax_notes = _build_tax_notes(
            llm.get("tax_notes") or [], anchors.get("tax_notes") or []
        )
        result.key_dates = _build_key_dates(llm.get("key_dates") or {})
        # Deadlines written in plain sentences («в течение 5 дней», «до 20.01.2027»):
        # when the model named no duties, the pattern layer carries the whole
        # calendar; when it did, its list is kept as-is so a duty is never
        # counted twice under two kinds.
        text = anchors.get("text") or ""
        if not result.obligations:
            for item in extract_obligations(
                text,
                base_date=result.date,
                amounts=anchors.get("amounts") or {},
            ):
                result.obligations.append(
                    Obligation(
                        party="",
                        kind=item["kind"],
                        description=item["description"],
                        amount=parse_amount(item["amount"]),
                        deadline_days=item["deadline_days"],
                        deadline_date=parse_date(item["deadline_date"]),
                    )
                )
                confidence[f"obligations[{len(result.obligations) - 1}].deadline_date"] = 0.8
        for name, value in extract_key_dates(text, base_date=result.date).items():
            result.key_dates.setdefault(name, value)

        for key, value in (llm.get("confidence") or {}).items():
            if isinstance(value, (int, float)):
                confidence.setdefault(str(key), _clamp(float(value)))
        result.warnings = list(warnings)
        result.field_confidence = {k: round(v, 3) for k, v in confidence.items()}
        return result

    def _merge_type(
        self,
        anchors: dict,
        llm: dict,
        confidence: dict[str, float],
        warnings: list[str],
    ) -> DocumentType:
        hint = anchors.get("type_hint") or "unknown"
        llm_type = str(llm.get("document_type") or "").strip().lower()
        llm_type = llm_type if llm_type in _VALID_TYPES else ""
        llm_conf = _clamp(float((llm.get("confidence") or {}).get("document_type", 0.0) or 0.0))

        if llm_type and hint not in ("unknown", "") and llm_type != hint:
            warnings.append(f"type_disagreement: pattern={hint}, llm={llm_type}")
            if llm_conf >= 0.75:
                confidence["document_type"] = llm_conf
                return DocumentType(llm_type)
            confidence["document_type"] = 0.6
            return DocumentType(hint)
        if llm_type and hint == llm_type:
            confidence["document_type"] = max(0.9, llm_conf)
            return DocumentType(llm_type)
        if llm_type:
            confidence["document_type"] = max(0.5, llm_conf)
            return DocumentType(llm_type)
        if hint in _VALID_TYPES and hint != "unknown":
            confidence["document_type"] = 0.7
            return DocumentType(hint)
        confidence["document_type"] = 0.2
        return DocumentType.UNKNOWN

    def _merge_scalar(
        self,
        anchor_value,
        llm_value,
        key: str,
        confidence: dict[str, float],
        warnings: list[str],
        llm_conf: float = 0.0,
    ) -> str:
        anchor_value = clean_text_value(anchor_value or "")
        llm_value = clean_text_value(llm_value or "")
        if anchor_value and llm_value and anchor_value != llm_value:
            warnings.append(f"{key}_disagreement: pattern={anchor_value}, llm={llm_value}")
            if llm_conf >= CONFIDENT_MODEL_WINS:
                confidence[key] = CONFIDENT_MODEL_WINS
                return llm_value
            confidence[key] = 0.7
            return anchor_value
        if anchor_value:
            confidence[key] = 0.95 if llm_value else 0.8
            return anchor_value
        if llm_value:
            confidence[key] = 0.75
            return llm_value
        return ""

    def _merge_date(
        self,
        anchor_dates: list[date],
        llm_value,
        confidence: dict[str, float],
        warnings: list[str],
        llm_conf: float = 0.0,
    ) -> date | None:
        llm_date = parse_date(llm_value)
        if llm_date and anchor_dates:
            if llm_date in anchor_dates:
                confidence["date"] = 0.95
                return llm_date
            warnings.append(f"date_disagreement: pattern={anchor_dates[0]}, llm={llm_date}")
            if llm_conf >= CONFIDENT_MODEL_WINS:
                confidence["date"] = CONFIDENT_MODEL_WINS
                return llm_date
            confidence["date"] = 0.7
            return anchor_dates[0]
        if llm_date:
            confidence["date"] = 0.8
            return llm_date
        if anchor_dates:
            confidence["date"] = 0.7
            return anchor_dates[0]
        return None


# ── entity builders ─────────────────────────────────────────────────


def _clamp(value: float, low: float = 0.0, high: float = 0.98) -> float:
    return max(low, min(high, value))


def _field_llm_conf(llm: dict, key: str) -> float:
    """Per-field confidence the model stated, 0.0 when it said nothing."""
    value = (llm.get("confidence") or {}).get(key, 0.0)
    try:
        return _clamp(float(value or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _evidence(value) -> str:
    return clean_text_value(str(value or ""))[:160]


#: Phrases that introduce a person signing on behalf of an organisation.
_SIGNATORY_MARKERS = (
    "в лице",
    "действующего на основании",
    "действующей на основании",
    "по доверенности",
    "от имени",
)


def _signs_for_organisation(text: str, full_name: str) -> bool:
    """True when the person is introduced as signing on behalf of an organisation.

    The name must follow a signatory phrase directly ("в лице заместителя директора
    Учреждения Очкивской О.С."). A phrase that belongs to the previous party is
    separated by a conjunction ("... по доверенности, и Шульгина И.Ю."), which is
    what stops the next person from being mislabelled as a representative.
    """
    surname = (full_name or "").split()[0] if full_name else ""
    if len(surname) < 4 or not text:
        return False
    stem = surname[:-2].lower() if len(surname) > 6 else surname.lower()
    lowered = text.lower()
    start = 0
    while True:
        pos = lowered.find(stem, start)
        if pos < 0:
            return False
        window = lowered[max(0, pos - 200):pos]
        marker_end = -1
        for marker in _SIGNATORY_MARKERS:
            found = window.rfind(marker)
            if found > marker_end:
                marker_end = found + len(marker)
        if marker_end >= 0:
            between = window[marker_end:]
            # "…по доверенности, и Шульгина" — the phrase belongs to the previous party.
            if not re.search(r"\bи\b", between):
                return True
        start = pos + 1


def _build_persons(
    raw: list[dict],
    anchors: dict,
    confidence: dict[str, float],
    warnings: list[str],
) -> list[Person]:
    persons: list[Person] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        person = Person(
            role=clean_text_value(item.get("role") or ""),
            full_name=clean_text_value(item.get("full_name") or ""),
            birth_date=parse_date(item.get("birth_date")),
            inn=re.sub(r"\D", "", str(item.get("inn") or "")),
            snils=re.sub(r"\D", "", str(item.get("snils") or "")),
            passport_series=re.sub(r"\D", "", str(item.get("passport_series") or "")),
            passport_number=re.sub(r"\D", "", str(item.get("passport_number") or "")),
            passport_issued_by=clean_text_value(item.get("passport_issued_by") or ""),
            passport_issue_date=parse_date(item.get("passport_issue_date")),
            passport_department_code=clean_text_value(item.get("passport_department_code") or ""),
            registration_address=clean_text_value(item.get("registration_address") or ""),
            phone=clean_text_value(item.get("phone") or ""),
            email=clean_text_value(item.get("email") or ""),
            evidence=_evidence(item.get("evidence")),
        )
        prefix = f"persons[{i}]"
        if person.inn and not inn_valid(person.inn):
            warnings.append(f"{prefix}.inn invalid checksum ({person.inn})")
            person.inn = ""
        if person.snils and not snils_valid(person.snils):
            warnings.append(f"{prefix}.snils invalid checksum")
            person.snils = ""
        if person.full_name:
            confidence.setdefault(f"{prefix}.full_name", 0.85 if person.evidence else 0.75)
            if not person.evidence:
                warnings.append(f"{prefix}.full_name without evidence")
        if person.inn:
            confidence[f"{prefix}.inn"] = 0.95
        if person.full_name:
            persons.append(person)

    known_passports = {(p["series"], p["number"]) for p in anchors.get("passports", [])}
    attached = {(p.passport_series, p.passport_number) for p in persons if p.passport_number}
    for series, number in known_passports - attached:
        if persons and not any(p.passport_number for p in persons):
            persons[0].passport_series = series
            persons[0].passport_number = number
            confidence[f"persons[0].passport"] = 0.95
        else:
            warnings.append(f"passport {series} {number} without owner")
    return persons


def _build_organizations(
    raw: list[dict],
    anchors: dict,
    confidence: dict[str, float],
    warnings: list[str],
) -> list[Organization]:
    orgs: list[Organization] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        org = Organization(
            role=clean_text_value(item.get("role") or ""),
            name=clean_text_value(item.get("name") or ""),
            inn=re.sub(r"\D", "", str(item.get("inn") or "")),
            ogrn=re.sub(r"\D", "", str(item.get("ogrn") or "")),
            kpp=re.sub(r"\D", "", str(item.get("kpp") or "")),
            address=clean_text_value(item.get("address") or ""),
            bik=re.sub(r"\D", "", str(item.get("bik") or "")),
            bank_account=re.sub(r"\D", "", str(item.get("bank_account") or "")),
            evidence=_evidence(item.get("evidence")),
        )
        prefix = f"organizations[{i}]"
        if org.inn and not inn_valid(org.inn):
            warnings.append(f"{prefix}.inn invalid checksum ({org.inn})")
            org.inn = ""
        if org.ogrn and not ogrn_valid(org.ogrn):
            warnings.append(f"{prefix}.ogrn invalid checksum ({org.ogrn})")
            org.ogrn = ""
        if org.name:
            orgs.append(org)
            confidence.setdefault(f"{prefix}.name", 0.85)
            if org.inn:
                confidence[f"{prefix}.inn"] = 0.95

    if not orgs:
        valid_inns = [v for v, ok in (anchors.get("inns") or {}).items() if ok]
        valid_ogrns = [v for v, ok in (anchors.get("ogrns") or {}).items() if ok]
        if valid_inns or valid_ogrns:
            orgs.append(
                Organization(
                    inn=valid_inns[0] if valid_inns else "",
                    ogrn=valid_ogrns[0] if valid_ogrns else "",
                )
            )
            confidence["organizations[0].inn"] = 0.9
            warnings.append("organization_name_missing")
    return orgs


def _clean_attributes(raw: object) -> dict:
    """attributes из ответа модели: только годные пары ключ→значение."""
    from backend.core.property_attributes import clean_attributes

    return clean_attributes(raw)


def _build_properties(
    raw: list[dict],
    anchors: dict,
    confidence: dict[str, float],
    warnings: list[str],
) -> list[Property]:
    props: list[Property] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        prop = Property(
            address=clean_text_value(item.get("address") or ""),
            cadastral_number=clean_text_value(item.get("cadastral_number") or ""),
            area_sqm=parse_amount(item.get("area_sqm")) if item.get("area_sqm") is not None else None,
            purpose=clean_text_value(item.get("purpose") or ""),
            property_type=clean_text_value(item.get("property_type") or ""),
            floor=clean_text_value(str(item.get("floor") or "")),
            share=clean_text_value(str(item.get("share") or "")),
            encumbrances=[clean_text_value(x) for x in (item.get("encumbrances") or []) if x],
            attributes=_clean_attributes(item.get("attributes")),
            evidence=_evidence(item.get("evidence")),
        )
        prefix = f"properties[{i}]"
        if prop.cadastral_number and not cadastral_valid(prop.cadastral_number):
            warnings.append(f"{prefix}.cadastral_number invalid format")
            prop.cadastral_number = ""
        if prop.address:
            confidence.setdefault(f"{prefix}.address", 0.85)
        if prop.cadastral_number:
            confidence[f"{prefix}.cadastral_number"] = 0.95
        if prop.address or prop.cadastral_number:
            props.append(prop)

    anchor_cadastrals = anchors.get("cadastrals") or []
    anchor_area = anchors.get("area_sqm")
    anchor_address = anchors.get("property_address") or ""
    if props:
        prop = props[0]
        if not prop.cadastral_number and anchor_cadastrals:
            prop.cadastral_number = anchor_cadastrals[0]
            confidence["properties[0].cadastral_number"] = 0.95
        if prop.area_sqm is None and anchor_area is not None:
            prop.area_sqm = Decimal(anchor_area)
            confidence["properties[0].area_sqm"] = 0.9
        if not prop.address and anchor_address:
            prop.address = anchor_address
            confidence["properties[0].address"] = 0.75
    elif anchor_cadastrals or anchor_address:
        prop = Property(
            address=anchor_address,
            cadastral_number=anchor_cadastrals[0] if anchor_cadastrals else "",
            area_sqm=Decimal(anchor_area) if anchor_area is not None else None,
        )
        props.append(prop)
        if anchor_address:
            confidence["properties[0].address"] = 0.75
        if anchor_cadastrals:
            confidence["properties[0].cadastral_number"] = 0.95
        warnings.append("property_from_anchors_only")
    return props


_AMOUNT_KINDS = ("price", "vat", "deposit", "remainder", "penalty", "rent")


def _build_amounts(
    raw: list[dict],
    anchors: dict,
    confidence: dict[str, float],
    warnings: list[str],
    llm_confidence: dict | None = None,
) -> list[MoneyAmount]:
    amounts: list[MoneyAmount] = []
    stated_amount_conf: dict[int, float] = {}
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        raw_value = item.get("amount")
        if raw_value is None or (isinstance(raw_value, str) and not raw_value.strip()):
            # The model emits {"kind": ..., "amount": null} for amounts it could
            # not find; that is absence, not an unparsable value.
            continue
        value = parse_amount(raw_value)
        if value is None:
            warnings.append(f"amounts[{i}] unparseable: {str(raw_value)[:40]}")
            continue
        kind = clean_text_value(item.get("kind") or "").lower()
        amounts.append(
            MoneyAmount(
                kind=kind if kind in _AMOUNT_KINDS else kind or "other",
                amount=value,
                currency=clean_text_value(item.get("currency") or "RUB")[:8],
                vat_included=item.get("vat_included") if isinstance(item.get("vat_included"), bool) else None,
                evidence=_evidence(item.get("evidence")),
            )
        )
        # Confidence the model itself stated for this amount (the prompt asks
        # for ``amounts[N].amount``); 0.9 is only the display default.
        stated = _field_llm_conf({"confidence": llm_confidence or {}}, f"amounts[{i}].amount")
        confidence[f"amounts[{i}].amount"] = stated or 0.9
        confidence[f"amounts[{i}].kind"] = 0.85
        stated_amount_conf[id(amounts[-1])] = stated

    anchor_amounts: dict = anchors.get("amounts") or {}
    for kind, value in anchor_amounts.items():
        existing = next((a for a in amounts if a.kind == kind), None)
        if existing is None:
            amounts.append(MoneyAmount(kind=kind, amount=Decimal(value)))
            confidence[f"amounts[{len(amounts)-1}].amount"] = 0.95
            confidence[f"amounts[{len(amounts)-1}].kind"] = 0.95
            continue
        if existing.amount and abs(Decimal(value) - existing.amount) > max(Decimal(1), existing.amount * Decimal("0.01")):
            warnings.append(
                f"amount_disagreement[{kind}]: pattern={value}, llm={existing.amount}"
            )
            # Same rule as scalars and dates: a model answer the model itself
            # marked as confident wins; otherwise the pattern value stays.
            if stated_amount_conf.get(id(existing), 0.0) >= CONFIDENT_MODEL_WINS:
                confidence[f"amounts[{amounts.index(existing)}].amount"] = CONFIDENT_MODEL_WINS
            else:
                existing.amount = Decimal(value)
                confidence[f"amounts[{amounts.index(existing)}].amount"] = 0.75
    return amounts


def _build_obligations(raw: list[dict]) -> list[Obligation]:
    out: list[Obligation] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("description"):
            continue
        deadline = item.get("deadline_days")
        out.append(
            Obligation(
                party=clean_text_value(item.get("party") or ""),
                kind=clean_text_value(item.get("kind") or ""),
                description=clean_text_value(item.get("description"))[:500],
                amount=parse_amount(item.get("amount")),
                deadline_days=int(deadline) if isinstance(deadline, (int, float, str)) and str(deadline).isdigit() else None,
                deadline_date=parse_date(item.get("deadline_date")),
            )
        )
    return out


def _build_tax_notes(raw_llm: list[dict], raw_anchors: list[dict]) -> list[TaxNote]:
    """Anchor notes first (с цитатой из текста), then what the model adds."""
    out: list[TaxNote] = []
    seen: set[tuple[str, str]] = set()
    for item in list(raw_anchors) + list(raw_llm):
        if not isinstance(item, dict):
            continue
        kind = clean_text_value(item.get("kind") or "")
        payer = clean_text_value(item.get("payer") or "")
        if not kind:
            continue
        key = (kind, payer)
        if key in seen:
            # A note with a figure beats an amountless duplicate of the same duty.
            if item_amount := parse_amount(item.get("amount")):
                for i, existing in enumerate(out):
                    if (existing.kind, existing.payer) == key and existing.amount is None:
                        out[i] = TaxNote(
                            kind=kind,
                            payer=payer,
                            legal_basis=clean_text_value(item.get("legal_basis") or "")[:200],
                            amount=item_amount,
                            quote=clean_text_value(item.get("quote") or "")[:600],
                        )
            continue
        seen.add(key)
        out.append(
            TaxNote(
                kind=kind,
                payer=payer,
                legal_basis=clean_text_value(item.get("legal_basis") or "")[:200],
                amount=parse_amount(item.get("amount")),
                quote=clean_text_value(item.get("quote") or "")[:600],
            )
        )
    return out


def _build_key_dates(raw: dict) -> dict[str, date]:
    out: dict[str, date] = {}
    for key, value in (raw or {}).items():
        parsed = parse_date(value)
        if parsed:
            out[str(key)] = parsed
    return out


def _merge_ocr_entities(anchors: dict, ocr_entities: dict) -> dict:
    """Fold the OCR provider's own entity hints into the anchor bag."""
    merged = dict(anchors)
    for key, target in (("persons", "ocr_person_names"), ("company", "ocr_company_names"),
                        ("addresses", "ocr_addresses"), ("document_number", "ocr_numbers")):
        value = ocr_entities.get(key)
        if value:
            merged[target] = value if isinstance(value, list) else [value]
    return merged


def _overall_confidence(result: AnalysisResult) -> float:
    values: dict[str, float] = {}
    fc = result.field_confidence
    if "document_type" in fc:
        values["document_type"] = fc["document_type"]
    if "number" in fc:
        values["number"] = fc["number"]
    if "date" in fc:
        values["date"] = fc["date"]
    if result.persons:
        values["persons"] = max(
            fc.get(f"persons[{i}].full_name", 0.6) for i in range(len(result.persons))
        )
    if result.organizations:
        values["organizations"] = max(
            fc.get(f"organizations[{i}].name", fc.get(f"organizations[{i}].inn", 0.6))
            for i in range(len(result.organizations))
        )
    if result.properties:
        values["properties"] = max(
            fc.get(f"properties[{i}].cadastral_number", fc.get(f"properties[{i}].address", 0.6))
            for i in range(len(result.properties))
        )
    if result.amounts:
        values["amounts"] = max(
            fc.get(f"amounts[{i}].amount", 0.7) for i in range(len(result.amounts))
        )
    total_weight = sum(w for k, w in _KEY_WEIGHTS if k in values)
    if not total_weight:
        return 0.0
    return round(sum(values[k] * w for k, w in _KEY_WEIGHTS if k in values) / total_weight, 3)
