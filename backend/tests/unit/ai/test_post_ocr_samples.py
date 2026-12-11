"""Replay the recorded post-OCR samples without OCR and without the model.

The pack in ``datasets/post_ocr_samples/`` holds anonymised input/output of the
analysis stage, so this test proves the fixtures are usable: it feeds the
recorded OCR text through the real analyzer with a provider that returns the
recorded answer, and checks the shipped behaviour end to end. A regression in
normalisation, merging, confidence or routing fails here with no model running.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.ai.document_analysis.analyzer import DocumentAnalyzer
from backend.ai.document_analysis.normalize import inn_valid, snils_valid

PACK = Path(__file__).resolve().parents[4] / "datasets" / "post_ocr_samples"
DKP = PACK / "dkp_2182_нши"
ACT = PACK / "act_2182_нши"


class ReplayProvider:
    """Stands in for the Qwen server: returns the recorded JSON answer."""

    model_name = "qwen4-replay"
    last_raw_answer = ""
    last_raw_meta: dict = {}

    def __init__(self, answer: dict) -> None:
        self._answer = answer

    async def chat_json(self, prompt: str, system: str, **kwargs) -> dict:  # noqa: ARG002
        return self._answer


def _replay(doc: Path):
    answer = json.loads((doc / "llm_raw_answer.json").read_text(encoding="utf-8"))
    text = (doc / "ocr_text.txt").read_text(encoding="utf-8")
    analyzer = DocumentAnalyzer(provider=ReplayProvider(answer))  # type: ignore[arg-type]
    return answer, text, analyzer


pytestmark = pytest.mark.skipif(
    not (DKP / "ocr_text.txt").exists(), reason="post-OCR sample pack is not present"
)


async def test_dkp_sample_replays_with_all_obligations() -> None:
    answer, text, analyzer = _replay(DKP)
    result = await analyzer.analyze(text, filename="dkp_2182.pdf")

    assert result.analysis_mode == "llm"
    assert result.document_type == "dkp"
    assert result.number == "2182-НШИ"
    assert len(result.obligations) == len(answer["obligations"]) == 7
    assert result.overall_confidence >= 0.9
    assert result.routing.review_state == "auto"
    assert result.warnings == []


async def test_act_sample_replays_without_manual_review() -> None:
    answer, text, analyzer = _replay(ACT)
    result = await analyzer.analyze(text, filename="act_2182.pdf")

    assert result.analysis_mode == "llm"
    assert result.document_type == "act"
    assert len(result.obligations) == len(answer["obligations"])
    assert result.routing.review_state == "auto"


def test_samples_are_anonymised_and_wellformed() -> None:
    for doc in (DKP, ACT):
        meta = json.loads((doc / "meta.json").read_text(encoding="utf-8"))
        assert meta["anonymized"] is True
        answer = json.loads((doc / "llm_raw_answer.json").read_text(encoding="utf-8"))
        for person in answer.get("persons") or []:
            if person.get("inn"):
                assert inn_valid(person["inn"]), person["inn"]
            if person.get("snils"):
                assert snils_valid(person["snils"]), person["snils"]
        text = (doc / "ocr_text.txt").read_text(encoding="utf-8")
        # Identifiers in the OCR text must match the masked answer, not the originals.
        assert "486003" not in text
        assert "78 0527 855 675" not in text
