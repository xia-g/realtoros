"""Unit tests for the post-OCR document analysis stage (no network, no DB)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from backend.ai.document_analysis import DocumentAnalyzer, DocumentType
from backend.ai.document_analysis.finetune import diff_fields, evaluate, load_golden, to_sft_records
from backend.ai.document_analysis.normalize import (
    cadastral_valid,
    extract_anchors,
    inn_valid,
    ogrn_valid,
    refold_lines,
    snils_valid,
)
from backend.ai.document_analysis.routing import build_routing
from backend.ai.document_analysis.schema import AnalysisResult
from backend.ai.llm_params import TASK_DEFAULTS, get_llm_params
from backend.ai.providers.qwen import QwenUnavailable

PROJECT_ROOT = Path(__file__).resolve().parents[4]
FIXTURE = PROJECT_ROOT / "backend/tests/integration/data/ocr_dkp_synthetic.json"
GOLDEN = PROJECT_ROOT / "datasets/golden/doc_analysis/dkp_synthetic_4471.jsonl"


def _ocr_text() -> str:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["raw_text"]


class FakeQwen:
    """Stands in for QwenProvider; records the prompt it was given."""

    model_name = "qwen4-test"

    def __init__(self, payload: dict | None = None, error: Exception | None = None):
        self.payload = payload or {}
        self.error = error
        self.prompts: list[str] = []

    async def chat_json(self, prompt: str, system_prompt: str, **kwargs) -> dict:
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.payload


class TestTextRepair:
    def test_refolds_word_per_line_ocr(self):
        raw = "ДОГОВОР\n№\n4471-СМ\nкупли-продажи\nнежилого\nпомещения\n"
        assert refold_lines(raw) == "ДОГОВОР № 4471-СМ купли-продажи нежилого помещения"

    def test_keeps_normal_text(self):
        text = "Договор купли-продажи\n\nПункт 1. Продавец передаёт объект покупателю.\n"
        assert refold_lines(text) == text


class TestValidators:
    @pytest.mark.parametrize(
        "inn",
        ["7832000076", "7840066803", "780100000090"],
    )
    def test_valid_inn(self, inn):
        assert inn_valid(inn)

    def test_invalid_inn(self):
        assert not inn_valid("7832000077")
        assert not inn_valid("12345")

    def test_valid_ogrn(self):
        assert ogrn_valid("1027809244561")
        assert not ogrn_valid("1027809244562")

    def test_snils(self):
        assert snils_valid("112-233-445 95")
        assert not snils_valid("112-233-445 96")

    def test_cadastral(self):
        assert cadastral_valid("78:07:0003009:0871")
        assert not cadastral_valid("78-07-0003009")


class TestAnchors:
    def test_reference_number_and_foreign_date_are_not_adopted(self):
        # An act opens with the contract it belongs to; neither that number nor
        # that date describe the act itself.
        text = (
            "К договору купли-продажи от 26.05.2026 № 4471-СМ\n"
            "АКТ\nприема-передачи нежилого помещения\n"
            "«29» июня 2026 г.\nСанкт-Петербург\n"
            "Паспорт 40 15 274951 выдан ТП № 27 08.06.2016\n"
        )
        anchors = extract_anchors(text)
        assert anchors.get("number") is None
        assert anchors["date"].isoformat() == "2026-06-29"
        assert anchors["dates"][0].isoformat() == "2026-06-29"

    def test_number_comes_from_the_document_title(self):
        assert extract_anchors("Договор аренды № 5 от 01.02.2026")["number"] == "5"
        assert extract_anchors("Соглашение № 12/2026 от 10.01.2026")["number"] == "12/2026"

    def test_real_dkp_anchors(self):
        anchors = extract_anchors(_ocr_text())
        assert anchors["number"] == "4471-СМ"
        assert anchors["type_hint"] == "dkp"
        assert anchors["dates"][0].isoformat() == "2026-05-26"
        assert anchors["cadastrals"] == ["78:07:0003009:0871"]
        assert anchors["area_sqm"] == Decimal("218.7")
        assert anchors["amounts"]["price"] == 18178000
        assert anchors["amounts"]["vat"] == 3278000
        assert anchors["amounts"]["deposit"] == 1817800
        assert anchors["amounts"]["remainder"] == 13082200
        assert anchors["passports"] == [{"series": "4015", "number": "274951"}]
        assert all(anchors["inns"].values())
        assert all(anchors["ogrns"].values())


class TestAnalyzer:
    @pytest.mark.asyncio
    async def test_degrades_to_anchors_when_model_is_down(self):
        analyzer = DocumentAnalyzer(provider=FakeQwen(error=QwenUnavailable("down")))
        result = await analyzer.analyze(_ocr_text(), filename="dkp.pdf")
        assert result.analysis_mode == "anchors_only"
        assert result.document_type is DocumentType.DKP
        assert result.routing.intent == "create_deal"
        assert result.routing.review_state == "manual"
        assert result.needs_review
        assert any(w.startswith("llm_unavailable") for w in result.warnings)
        assert result.amounts[0].kind == "price"

    @pytest.mark.asyncio
    async def test_merge_prefers_checksum_anchors(self):
        payload = {
            "document_type": "dkp",
            "number": "4471-СМ",
            "date": "2026-05-26",
            "persons": [
                {
                    "role": "buyer",
                    "full_name": "Соколова Мария Андреевна",
                    "inn": "780100000090",
                    "passport_series": "4015",
                    "passport_number": "274951",
                    "evidence": "Соколова Мария Андреевна",
                }
            ],
            "organizations": [
                {
                    "role": "seller",
                    "name": "Комитет имущественных отношений Санкт-Петербурга",
                    "inn": "7832000076",
                    "ogrn": "1027809244561",
                    "evidence": "Комитет имущественных отношений",
                },
                {"role": "seller", "name": "Битый ИНН", "inn": "1234567890"},
            ],
            "properties": [
                {
                    "cadastral_number": "78:07:0003009:0871",
                    "address": "Санкт-Петербург, наб. Примерная, д. 1",
                    "area_sqm": 218.7,
                }
            ],
            "amounts": [
                {"kind": "price", "amount": 15000000, "currency": "RUB"},
                {"kind": "vat", "amount": 3278000, "currency": "RUB"},
            ],
            "confidence": {"document_type": 0.95, "number": 0.95},
        }
        fake = FakeQwen(payload)
        result = await DocumentAnalyzer(provider=fake).analyze(_ocr_text(), filename="dkp.pdf")

        assert result.analysis_mode == "llm"
        prices = [a.amount for a in result.amounts if a.kind == "price"]
        assert prices[0] == 18178000  # anchor wins over the model's guess
        assert any("amount_disagreement[price]" in w for w in result.warnings)
        assert result.organizations[1].inn == ""
        assert any("organizations[1].inn invalid checksum" in w for w in result.warnings)
        assert result.persons[0].full_name == "Соколова Мария Андреевна"
        assert result.persons[0].passport_number == "274951"
        assert result.routing.review_state == "manual"  # checksum warning
        assert "4471-СМ" in fake.prompts[0]
        assert "Соколова" in fake.prompts[0]

    @pytest.mark.asyncio
    async def test_result_is_json_serialisable(self):
        result = await DocumentAnalyzer(provider=FakeQwen()).analyze("Договор аренды № 5")
        payload = json.loads(json.dumps(result.to_json_dict(), ensure_ascii=False))
        assert payload["schema_version"] == "doc-analysis/1.0"
        assert payload["document_type"] == "lease"


class TestRouting:
    def test_routing_sees_the_real_confidence(self):
        # Regression: build_routing used to run before overall_confidence was
        # computed, so every document looked like 0.00 and was forced to manual.
        result = AnalysisResult(
            document_type=DocumentType.DKP,
            document_family="contract",
            overall_confidence=0.92,
            field_confidence={"document_type": 0.9, "number": 0.9, "date": 0.9},
        )
        routing = build_routing(result, min_confidence=0.75)
        assert routing.review_state == "auto"
        assert not any("ниже порога" in warning for warning in result.warnings)

    def test_low_confidence_still_requires_review(self):
        result = AnalysisResult(
            document_type=DocumentType.DKP,
            document_family="contract",
            overall_confidence=0.4,
        )
        routing = build_routing(result, min_confidence=0.75)
        assert routing.review_state == "manual"
        assert any("ниже порога" in warning for warning in result.warnings)

    def test_passport_requires_manual_identity_check(self):
        result = AnalysisResult(document_type=DocumentType.PASSPORT, document_family="passport")
        routing = build_routing(result, min_confidence=0.5)
        assert routing.review_state == "manual"
        assert [s.action for s in routing.steps][:2] == [
            "update_client_identity",
            "verify_identity",
        ]

    def test_unknown_is_blocked(self):
        result = AnalysisResult(document_type=DocumentType.UNKNOWN)
        routing = build_routing(result, min_confidence=0.75)
        assert routing.review_state == "blocked"
        assert routing.intent == "manual_review"


class TestFinetuneArtifacts:
    def test_sft_record_shape(self):
        records = load_golden(GOLDEN)
        sft = to_sft_records(records)
        assert len(sft) == 1
        roles = [m["role"] for m in sft[0]["messages"]]
        assert roles == ["system", "user", "assistant"]
        assert json.loads(sft[0]["messages"][2]["content"])["document_type"] == "dkp"

    @pytest.mark.asyncio
    async def test_eval_is_perfect_when_model_matches_golden(self):
        record = load_golden(GOLDEN)[0]
        analyzer = DocumentAnalyzer(provider=FakeQwen(record["expected"]))
        actual = await analyzer.analyze(record["text"], filename=record["id"])
        report = evaluate([(actual, record["expected"])])
        assert report["document_type_accuracy"] == 1.0
        assert report["entity_field_f1"] == 1.0
        assert diff_fields(actual, record["expected"]) == []


class _FakeConfig:
    """Attribute bag stand-in for ``Settings``."""

    def __init__(self, **values):
        self._values = values

    def __getattr__(self, item):
        return self._values.get(item)


class TestLLMParams:
    def test_task_defaults_are_used_when_nothing_is_configured(self):
        params = get_llm_params("doc_analysis", _FakeConfig())
        assert params.max_tokens == 8192
        assert params.temperature == 0.0
        assert params.enable_thinking is False
        assert params.timeout_s == 900.0

    def test_task_override_wins(self):
        cfg = _FakeConfig(
            LLM_DOC_ANALYSIS_MAX_TOKENS=4096,
            LLM_DOC_ANALYSIS_TEMPERATURE=0.1,
            LLM_DOC_ANALYSIS_ENABLE_THINKING=True,
            LLM_DOC_ANALYSIS_TIMEOUT_S=90.0,
        )
        params = get_llm_params("doc_analysis", cfg)
        assert (params.max_tokens, params.temperature) == (4096, 0.1)
        assert params.enable_thinking is True
        assert params.timeout_s == 90.0

    def test_global_defaults_fill_the_gaps(self):
        # A profile that declares only some keys takes the rest from LLM_DEFAULT_*.
        TASK_DEFAULTS["_partial_test"] = {"max_tokens": 512}
        try:
            cfg = _FakeConfig(LLM_DEFAULT_TIMEOUT_S=45.0, LLM_DEFAULT_TEMPERATURE=0.2,
                              LLM_DEFAULT_ENABLE_THINKING=True)
            params = get_llm_params("_partial_test", cfg)
        finally:
            TASK_DEFAULTS.pop("_partial_test", None)
        assert params.max_tokens == 512
        assert params.timeout_s == 45.0
        assert params.temperature == 0.2
        assert params.enable_thinking is True

    def test_legacy_doc_analysis_timeout_is_honoured(self):
        params = get_llm_params("doc_analysis", _FakeConfig(DOC_ANALYSIS_TIMEOUT_S=120.0))
        assert params.timeout_s == 120.0

    def test_unknown_task_is_rejected(self):
        with pytest.raises(KeyError):
            get_llm_params("no_such_task", _FakeConfig())

    @pytest.mark.asyncio
    async def test_analyzer_passes_task_profile_to_the_model(self):
        class RecordingQwen:
            model_name = "qwen4-test"

            def __init__(self):
                self.kwargs: dict = {}

            async def chat_json(self, prompt, system_prompt, **kwargs):
                self.kwargs = kwargs
                return {}

        provider = RecordingQwen()
        await DocumentAnalyzer(provider=provider).analyze("Договор аренды № 5")  # type: ignore[arg-type]
        assert provider.kwargs == {
            "max_tokens": 8192,
            "temperature": 0.0,
            "enable_thinking": False,
            "timeout": 900.0,
        }


class _AnswerProvider:
    """Returns a fixed JSON answer and records nothing else."""

    model_name = "qwen4-stub"
    last_raw_answer = ""
    last_raw_meta: dict = {}

    def __init__(self, answer: dict) -> None:
        self._answer = answer

    async def chat_json(self, prompt: str, system: str, **kwargs) -> dict:  # noqa: ARG002
        return self._answer


class TestSignatoryRoles:
    """A person signing for an organisation must not be recorded as the party."""

    @pytest.mark.asyncio
    async def test_signatory_in_lice_becomes_representative(self):
        provider = _AnswerProvider(
            {
                "document_type": "act",
                "persons": [
                    {
                        "role": "seller",
                        "full_name": "Очкивская Ольга Сергеевна",
                        "evidence": "заместителя директора Учреждения Очкивской Ольги Сергеевны",
                    },
                    {
                        "role": "buyer",
                        "full_name": "Шульгина Ирина Юрьевна",
                        "evidence": "Шульгина Ирина Юрьевна, 15.07.1983 года рождения",
                    },
                ],
                "organizations": [
                    {
                        "role": "seller",
                        "name": "Комитет имущественных отношений Санкт-Петербурга",
                        "evidence": "Комитет имущественных отношений — Санкт-Петербурга",
                    }
                ],
                "confidence": {"document_type": 0.95},
            }
        )
        act_text = (
            "АКТ приема-передачи нежилого помещения. "
            "Санкт-Петербургское государственное казенное учреждение «Имущество Санкт-Петербурга», "
            "именуемое «Продавец», в лице заместителя директора Учреждения Очкивской Ольги Сергеевны, "
            "действующего на основании доверенности, и Шульгина Ирина Юрьевна, 15.07.1983 года рождения."
        )
        result = await DocumentAnalyzer(provider=provider).analyze(act_text)
        roles = {p.full_name: p.role for p in result.persons}
        assert roles["Очкивская Ольга Сергеевна"] == "representative"
        assert roles["Шульгина Ирина Юрьевна"] == "buyer"

    @pytest.mark.asyncio
    async def test_owner_keeps_party_role_without_signatory_phrasing(self):
        provider = _AnswerProvider(
            {
                "document_type": "dkp",
                "persons": [
                    {"role": "seller", "full_name": "Соколов Иван Петрович", "evidence": "Соколов Иван Петрович"}
                ],
                "confidence": {"document_type": 0.95},
            }
        )
        result = await DocumentAnalyzer(provider=provider).analyze("ДОГОВОР купли-продажи")
        assert result.persons[0].role == "seller"


class TestTaxNotes:
    DKP = (
        "2.1. Цена продажи Объекта составляет 18 178 000 рублей, в том числе налог на "
        "добавленную стоимость (далее – НДС) составляет 3 278 000 рублей. "
        "В случае, если Покупателем является юридическое лицо или индивидуальный "
        "предприниматель, уплата НДС в соответствии с пунктом 3 статьи 161 Налогового "
        "кодекса Российской Федерации осуществляется Покупателем."
    )

    def test_anchor_keeps_vat_agent_duty_with_quote(self):
        anchors = extract_anchors(self.DKP)
        notes = anchors["tax_notes"]
        assert len(notes) == 1
        note = notes[0]
        assert note["kind"] == "vat_agent"
        assert note["payer"] == "buyer"
        assert note["legal_basis"] == "п. 3 ст. 161 НК РФ"
        assert "Покупателем" in note["quote"]
        assert "161" in note["quote"]
        assert note["amount"] == 3278000

    def test_plain_vat_without_agent_rule_is_not_a_note(self):
        anchors = extract_anchors("Цена 1 200 000 рублей, в том числе НДС 200 000 рублей.")
        assert anchors["tax_notes"] == []

    @pytest.mark.asyncio
    async def test_model_note_is_merged_with_anchor(self):
        class Provider:
            async def complete(self, **_):
                return json.dumps(
                    {
                        "document_type": "dkp",
                        "tax_notes": [
                            {"kind": "vat_agent", "payer": "buyer", "legal_basis": "161 НК"}
                        ],
                        "confidence": {"document_type": 0.9},
                    }
                )

        result = await DocumentAnalyzer(provider=Provider()).analyze(self.DKP)
        assert len(result.tax_notes) == 1
        assert result.tax_notes[0].legal_basis == "п. 3 ст. 161 НК РФ"


class TestTaxPromptContract:
    """The prompt must ask for every tax kind, not just agent VAT."""

    def test_prompt_lists_every_tax_kind(self):
        from backend.ai.document_analysis.prompt import SYSTEM_PROMPT, TAX_NOTE_KINDS

        for kind in TAX_NOTE_KINDS:
            assert kind in SYSTEM_PROMPT
        assert "{tax_kinds}" not in SYSTEM_PROMPT

    def test_prompt_demands_all_tax_mentions(self):
        from backend.ai.document_analysis.prompt import SYSTEM_PROMPT

        rule = SYSTEM_PROMPT.split("11a.")[1].split("12.")[0]
        assert "ВСЕ налоговые правила" in rule
        assert "quote" in rule
        assert "tax_notes не выводи" in rule
