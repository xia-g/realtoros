"""OCR sandbox endpoints — filename hygiene, OCR-node parsing, LLM opt-in.

No network, no database: the OCR-node client and the analyzer are patched, and
the temporary directory is redirected to a fixture path.
"""

from __future__ import annotations

import json
import uuid

import pytest

from backend.api.routes import ocr_lab


class _FakeUpload:
    """Minimal UploadFile stand-in: the endpoint only reads ``filename``/``read``."""

    def __init__(self, filename: str, content: bytes = b"scan-bytes") -> None:
        self.filename = filename
        self._content = content

    async def read(self) -> bytes:
        return self._content


def _completed_payload(
    text: str = "Текст документа", pages: int = 2, confidence: float = 0.9
) -> dict:
    return {
        "status": "completed",
        "normalized_document": {
            "raw_text": text,
            "page_count": pages,
            "confidence": {"overall_confidence": confidence},
        },
    }


def _fake_submit(job_id: str = "job-1", warnings: list[str] | None = None):
    async def _submit(file_content, filename, lang, dpi):
        return job_id, list(warnings or [])

    return _submit


def _fake_poll(payload: dict):
    async def _poll(job_id):
        return payload

    return _poll


@pytest.fixture()
def lab_dir(tmp_path, monkeypatch):
    """Redirect the sandbox temp directory to a fixture path."""
    monkeypatch.setattr(ocr_lab, "OCR_LAB_DIR", str(tmp_path))
    return tmp_path


# ── tokenization / filename hygiene ─────────────────────────────────────────


class TestFilenameHygiene:
    def test_token_is_a_uuid_string(self) -> None:
        token = ocr_lab._lab_token()
        assert isinstance(token, str)
        assert str(uuid.UUID(token)) == token

    def test_tokens_are_unique(self) -> None:
        assert ocr_lab._lab_token() != ocr_lab._lab_token()

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("report.pdf", "report.pdf"),
            ("a-1_b.txt", "a-1_b.txt"),
            ("../../etc/passwd", "passwd"),  # directory components dropped
            ("a b/c d?.txt", "c_d_.txt"),  # spaces and '?' collapsed to '_'
            ("..", "document"),  # keeps nothing safe -> constant
            ("", "document"),
            ("Договор 2024.pdf", "2024.pdf"),  # cyrillic run transliterated away
        ],
    )
    def test_sanitize_collapses_unsafe_characters(self, raw: str, expected: str) -> None:
        assert ocr_lab._sanitize_filename(raw) == expected

    def test_lab_path_is_token_double_underscore_name(self, lab_dir) -> None:
        path = ocr_lab._lab_path("TOKEN", "report 1.pdf")
        assert path.name == "TOKEN__report_1.pdf"
        assert path.parent == lab_dir

    def test_save_temp_writes_the_token_named_file(self, lab_dir) -> None:
        written = ocr_lab._save_temp("tok-123", "scan.pdf", b"payload")
        assert written.name == "tok-123__scan.pdf"
        assert written.read_bytes() == b"payload"


# ── OCR-node response parsing ────────────────────────────────────────────────


class TestParseOcrPayload:
    def test_reads_text_pages_and_confidence(self) -> None:
        parsed = ocr_lab._parse_ocr_payload(_completed_payload("ДОГОВОР № 5", pages=3, confidence=0.87))
        assert parsed == {"text": "ДОГОВОР № 5", "pages": 3, "ocr_confidence": 0.87}

    def test_missing_fields_degrade_to_defaults(self) -> None:
        assert ocr_lab._parse_ocr_payload({"status": "completed"}) == {
            "text": "",
            "pages": 0,
            "ocr_confidence": None,
        }

    def test_none_payload_is_empty(self) -> None:
        assert ocr_lab._parse_ocr_payload(None) == {"text": "", "pages": 0, "ocr_confidence": None}

    def test_non_numeric_pages_and_confidence_degrade(self) -> None:
        parsed = ocr_lab._parse_ocr_payload(
            {
                "normalized_document": {
                    "raw_text": "x",
                    "page_count": "oops",
                    "confidence": {"overall_confidence": "bad"},
                }
            }
        )
        assert parsed["pages"] == 0
        assert parsed["ocr_confidence"] is None


# ── OCR-node submission (lang / dpi form fields) ────────────────────────────


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


class _FakeAsyncClient:
    def __init__(self, responses: list[_FakeResponse], record: list[dict]) -> None:
        self._responses = list(responses)
        self._record = record

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, files=None, data=None):
        self._record.append({"url": url, "files": files, "data": data})
        return self._responses.pop(0)


def _patch_client(monkeypatch, responses, record) -> None:
    import httpx

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: _FakeAsyncClient(responses, record)
    )


class TestOcrSubmit:
    @pytest.mark.asyncio
    async def test_lang_and_dpi_are_sent_as_form_fields(self, monkeypatch) -> None:
        record: list[dict] = []
        _patch_client(
            monkeypatch,
            [_FakeResponse(202, {"job_id": "j1", "lang": "rus+eng", "dpi": 300})],
            record,
        )
        job_id, warnings = await ocr_lab._ocr_submit(b"bytes", "f.pdf", "rus+eng", 300)
        assert job_id == "j1"
        assert warnings == []
        assert record[0]["data"] == {"lang": "rus+eng", "dpi": "300"}
        assert "file" in record[0]["files"]

    @pytest.mark.asyncio
    async def test_unconfirmed_params_add_a_warning_not_an_error(self, monkeypatch) -> None:
        record: list[dict] = []
        _patch_client(monkeypatch, [_FakeResponse(202, {"job_id": "j1"})], record)
        job_id, warnings = await ocr_lab._ocr_submit(b"bytes", "f.pdf", "rus+eng", 300)
        assert job_id == "j1"
        assert "ocr_node_ignored_ocr_parameters" in warnings

    @pytest.mark.asyncio
    async def test_node_rejecting_extra_fields_is_retried_without_them(self, monkeypatch) -> None:
        record: list[dict] = []
        _patch_client(
            monkeypatch,
            [_FakeResponse(422, {"detail": "unsupported"}), _FakeResponse(202, {"job_id": "j2"})],
            record,
        )
        job_id, warnings = await ocr_lab._ocr_submit(b"bytes", "f.pdf", "rus+eng", 300)
        assert job_id == "j2"
        assert "ocr_node_ignored_ocr_parameters" in warnings
        assert record[0]["data"] == {"lang": "rus+eng", "dpi": "300"}
        assert record[1]["data"] is None  # retried the intake way

    def test_node_echo_detection(self) -> None:
        assert ocr_lab._node_echoes_params({"params": {"lang": "rus"}}, "rus", 300)
        assert ocr_lab._node_echoes_params({"dpi": 300}, "rus", 300)
        assert ocr_lab._node_echoes_params({"languages": ["rus"]}, "rus", 300)
        assert not ocr_lab._node_echoes_params({"job_id": "x"}, "rus", 300)


# ── endpoint: use_llm gate ───────────────────────────────────────────────────


class TestRecognizeEndpoint:
    @pytest.mark.asyncio
    async def test_use_llm_false_never_builds_the_analyzer(self, lab_dir, monkeypatch) -> None:
        monkeypatch.setattr(ocr_lab, "_ocr_submit", _fake_submit())
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _fake_poll(_completed_payload("Текст документа")))

        touched = {"analyzer": False, "config": False}

        class _ExplodingAnalyzer:
            def __init__(self, *args, **kwargs):
                touched["analyzer"] = True
                raise AssertionError("analyzer must not run when use_llm=false")

        async def _exploding_config(task):
            touched["config"] = True
            raise AssertionError("task config must not load when use_llm=false")

        monkeypatch.setattr(ocr_lab, "DocumentAnalyzer", _ExplodingAnalyzer)
        monkeypatch.setattr(ocr_lab, "load_task_ai_config", _exploding_config)

        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("scan.pdf"),
            languages="rus+eng",
            dpi=300,
            use_llm=False,
            prompt="",
            document_type_hint="",
            tenant=object(),
        )

        assert touched == {"analyzer": False, "config": False}
        assert resp.analysis is None
        assert resp.llm_ms is None
        assert resp.model is None
        assert resp.text == "Текст документа"
        assert resp.pages == 2
        assert resp.ocr_confidence == 0.9
        assert isinstance(resp.token, str)
        assert resp.filename == "scan.pdf"
        # the temp file is written under the token name
        assert (lab_dir / f"{resp.token}__scan.pdf").exists()

    @pytest.mark.asyncio
    async def test_use_llm_true_runs_the_analyzer_with_the_ocr_text(self, lab_dir, monkeypatch) -> None:
        monkeypatch.setattr(ocr_lab, "_ocr_submit", _fake_submit())
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _fake_poll(_completed_payload("Текст документа", pages=4)))

        captured: dict = {}

        class _FakeResult:
            model = "qwen-test"

            def to_json_dict(self) -> dict:
                return {"document_type": "dkp", "analysis_mode": "llm"}

        class _FakeAnalyzer:
            def __init__(self, provider=None, enabled=None, task_config=None):
                captured["task_config"] = task_config

            async def analyze(
                self,
                text,
                *,
                filename="",
                ocr_entities=None,
                page_count=0,
                doc_type_hint="",
                prompt_override=None,
            ):
                captured.update(
                    text=text,
                    filename=filename,
                    page_count=page_count,
                    doc_type_hint=doc_type_hint,
                    prompt_override=prompt_override,
                )
                return _FakeResult()

        async def _config(task):
            assert task == "post_ocr"
            return object()

        monkeypatch.setattr(ocr_lab, "DocumentAnalyzer", _FakeAnalyzer)
        monkeypatch.setattr(ocr_lab, "load_task_ai_config", _config)

        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("dkp.pdf"),
            languages="rus+eng",
            dpi=300,
            use_llm=True,
            prompt="",
            document_type_hint="dkp",
            tenant=object(),
        )

        assert resp.analysis == {"document_type": "dkp", "analysis_mode": "llm"}
        assert resp.model == "qwen-test"
        assert isinstance(resp.llm_ms, int)
        # empty prompt → the analyzer builds its standard template (no override)
        assert captured["prompt_override"] is None
        assert captured["text"] == "Текст документа"
        assert captured["page_count"] == 4
        assert captured["doc_type_hint"] == "dkp"

    @pytest.mark.asyncio
    async def test_custom_prompt_is_substituted_and_used_as_override(self, lab_dir, monkeypatch) -> None:
        monkeypatch.setattr(ocr_lab, "_ocr_submit", _fake_submit())
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _fake_poll(_completed_payload("ТЕКСТ OCR")))

        captured: dict = {}

        class _FakeResult:
            model = "qwen-test"

            def to_json_dict(self) -> dict:
                return {"document_type": "lease"}

        class _FakeAnalyzer:
            def __init__(self, *args, **kwargs):
                pass

            async def analyze(self, text, *, prompt_override=None, **kwargs):
                captured["prompt_override"] = prompt_override
                return _FakeResult()

        async def _config(task):
            return object()

        monkeypatch.setattr(ocr_lab, "DocumentAnalyzer", _FakeAnalyzer)
        monkeypatch.setattr(ocr_lab, "load_task_ai_config", _config)

        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("x.pdf"),
            languages="rus+eng",
            dpi=300,
            use_llm=True,
            prompt="Ответь JSON по тексту: {{text}}",
            document_type_hint="",
            tenant=object(),
        )

        assert resp.analysis == {"document_type": "lease"}
        assert captured["prompt_override"] == "Ответь JSON по тексту: ТЕКСТ OCR"

    @pytest.mark.asyncio
    async def test_ocr_param_warning_from_the_node_is_surfaced(self, lab_dir, monkeypatch) -> None:
        monkeypatch.setattr(
            ocr_lab,
            "_ocr_submit",
            _fake_submit(warnings=["ocr_node_ignored_ocr_parameters"]),
        )
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _fake_poll(_completed_payload()))

        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("x.pdf"),
            languages="rus+eng",
            dpi=300,
            use_llm=False,
            prompt="",
            document_type_hint="",
            tenant=object(),
        )
        assert "ocr_node_ignored_ocr_parameters" in resp.warnings

    @pytest.mark.asyncio
    async def test_missing_filename_is_rejected(self, lab_dir, monkeypatch) -> None:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await ocr_lab.ocr_lab_recognize(
                file=_FakeUpload(""),
                languages="rus+eng",
                dpi=300,
                use_llm=False,
                prompt="",
                document_type_hint="",
                tenant=object(),
            )
        assert exc.value.status_code == 400


# ── prompt helpers ───────────────────────────────────────────────────────────


class TestPromptHelpers:
    def test_placeholder_is_substituted(self) -> None:
        assert ocr_lab._compose_prompt("A{{text}}B", "TXT") == "ATXTB"

    def test_template_without_marker_gets_the_text_appended(self) -> None:
        out = ocr_lab._compose_prompt("Do it", "TXT")
        assert out.startswith("Do it")
        assert "<<<" in out and ">>>" in out and "TXT" in out

    @pytest.mark.asyncio
    async def test_prompt_endpoint_returns_a_bounded_usable_template(self) -> None:
        resp = await ocr_lab.ocr_lab_prompt(tenant=object())
        assert ocr_lab.TEXT_PLACEHOLDER in resp.prompt
        assert "документ" in resp.prompt.lower()
        assert len(resp.prompt) <= ocr_lab._PROMPT_MAX_CHARS


# ── analyzer: prompt_override contract ───────────────────────────────────────


class TestAnalyzerPromptOverride:
    """``prompt_override`` replaces the standard user prompt, nothing else."""

    class _FakeProvider:
        model_name = "qwen-test"

        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.system_prompts: list[str] = []

        async def chat_json(self, prompt: str, system_prompt: str, **kwargs) -> dict:
            self.prompts.append(prompt)
            self.system_prompts.append(system_prompt)
            return {"document_type": "dkp"}

    @pytest.mark.asyncio
    async def test_override_is_sent_verbatim(self) -> None:
        from backend.ai.document_analysis import DocumentAnalyzer
        from backend.ai.document_analysis.prompt import SYSTEM_PROMPT

        provider = self._FakeProvider()
        result = await DocumentAnalyzer(provider=provider).analyze(
            "Договор купли-продажи нежилого помещения",
            filename="x.pdf",
            prompt_override="CUSTOM USER PROMPT",
        )
        assert provider.prompts == ["CUSTOM USER PROMPT"]
        # the system message is unchanged by the override
        assert provider.system_prompts == [SYSTEM_PROMPT]
        assert result.analysis_mode == "llm"

    @pytest.mark.asyncio
    async def test_default_uses_the_standard_template(self) -> None:
        from backend.ai.document_analysis import DocumentAnalyzer

        provider = self._FakeProvider()
        await DocumentAnalyzer(provider=provider).analyze(
            "Договор купли-продажи нежилого помещения", filename="dkp.pdf"
        )
        # the standard prompt carries the document text; the override test above
        # proves the two paths are distinct.
        assert "Договор купли-продажи нежилого помещения" in provider.prompts[0]


class TestRecognizeTextFile:
    """Текстовый файл не отправляется в OCR-узел: Tesseract вернул бы пусто."""

    @pytest.mark.asyncio
    async def test_txt_is_read_directly_and_ocr_node_is_not_called(self, lab_dir, monkeypatch) -> None:
        async def _forbidden_submit(*args, **kwargs):
            raise AssertionError("текстовый файл не должен уходить в OCR-узел")

        async def _forbidden_poll(*args, **kwargs):
            raise AssertionError("опрашивать OCR-узел для текстового файла нечего")

        monkeypatch.setattr(ocr_lab, "_ocr_submit", _forbidden_submit)
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _forbidden_poll)

        body = (
            "ВЫПИСКА ИЗ ЕДИНОГО ГОСУДАРСТВЕННОГО РЕЕСТРА НЕДВИЖИМОСТИ\n"
            "Кадастровый номер: 78:07:0003009:1342"
        ).encode("utf-8")
        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("выписка.txt", body),
            languages="rus+eng",
            dpi=300,
            use_llm=False,
            prompt="",
            document_type_hint="",
            tenant=object(),
        )

        assert resp.text == body.decode("utf-8")
        assert resp.pages == 1
        assert resp.ocr_confidence == 1.0
        assert resp.ocr_ms == 0
        assert "native_text_used" in resp.warnings

    @pytest.mark.asyncio
    async def test_pdf_still_goes_through_ocr(self, lab_dir, monkeypatch) -> None:
        called = {"submit": 0}

        async def _submit(*args, **kwargs):
            called["submit"] += 1
            return "job-1", []

        monkeypatch.setattr(ocr_lab, "_ocr_submit", _submit)
        monkeypatch.setattr(ocr_lab, "_ocr_poll", _fake_poll(_completed_payload("Текст из PDF")))

        resp = await ocr_lab.ocr_lab_recognize(
            file=_FakeUpload("scan.pdf", b"%PDF-1.4"),
            languages="rus+eng",
            dpi=300,
            use_llm=False,
            prompt="",
            document_type_hint="",
            tenant=object(),
        )

        assert called["submit"] == 1
        assert resp.text == "Текст из PDF"
        assert "native_text_used" not in resp.warnings

