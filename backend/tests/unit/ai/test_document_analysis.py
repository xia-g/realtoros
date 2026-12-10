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
CAPTURED = PROJECT_ROOT / "backend/tests/integration/data/ocr_dkp_2182_captured.json"
GOLDEN = PROJECT_ROOT / "datasets/golden/doc_analysis/dkp_2182_nshi.jsonl"


def _ocr_text() -> str:
    return json.loads(CAPTURED.read_text(encoding="utf-8"))["raw_text"]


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
        raw = "ДОГОВОР\n№\n2182-НШИ\nкупли-продажи\nнежилого\nпомещения\n"
        assert refold_lines(raw) == "ДОГОВОР № 2182-НШИ купли-продажи нежилого помещения"

    def test_keeps_normal_text(self):
        text = "Договор купли-продажи\n\nПункт 1. Продавец передаёт объект покупателю.\n"
        assert refold_lines(text) == text


class TestValidators:
    @pytest.mark.parametrize(
        "inn",
        ["7832000076", "7840066803", "780527855675"],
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
        assert snils_valid("110-567-192 27")
        assert not snils_valid("110-567-192 28")

    def test_cadastral(self):
        assert cadastral_valid("78:07:0003009:1342")
        assert not cadastral_valid("78-07-0003009")


class TestAnchors:
    def test_reference_number_and_foreign_date_are_not_adopted(self):
        # An act opens with the contract it belongs to; neither that number nor
        # that date describe the act itself.
        text = (
            "К договору купли-продажи от 26.05.2026 № 2182-НШИ\n"
            "АКТ\nприема-передачи нежилого помещения\n"
            "«29» июня 2026 г.\nСанкт-Петербург\n"
            "Паспорт 40 15 486003 выдан ТП № 27 08.06.2016\n"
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
        assert anchors["number"] == "2182-НШИ"
        assert anchors["type_hint"] == "dkp"
        assert anchors["dates"][0].isoformat() == "2026-05-26"
        assert anchors["cadastrals"] == ["78:07:0003009:1342"]
        assert anchors["area_sqm"] == Decimal("218.7")
        assert anchors["amounts"]["price"] == 18178000
        assert anchors["amounts"]["vat"] == 3278000
        assert anchors["amounts"]["deposit"] == 1817800
        assert anchors["amounts"]["remainder"] == 13082200
        assert anchors["passports"] == [{"series": "4015", "number": "486003"}]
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
            "number": "2182-НШИ",
            "date": "2026-05-26",
            "persons": [
                {
                    "role": "buyer",
                    "full_name": "Шульгина Ирина Юрьевна",
                    "inn": "780527855675",
                    "passport_series": "4015",
                    "passport_number": "486003",
                    "evidence": "Шульгина Ирина Юрьевна",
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
                    "cadastral_number": "78:07:0003009:1342",
                    "address": "Санкт-Петербург, наб. Петроградская, д. 18",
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
        assert result.persons[0].full_name == "Шульгина Ирина Юрьевна"
        assert result.persons[0].passport_number == "486003"
        assert result.routing.review_state == "manual"  # checksum warning
        assert "2182-НШИ" in fake.prompts[0]
        assert "Шульгина" in fake.prompts[0]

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
        assert params.timeout_s == 600.0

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
            "timeout": 600.0,
        }
