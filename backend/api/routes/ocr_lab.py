"""OCR sandbox endpoints — recognise a document without an organization binding.

An operator-facing lab: upload a file, run OCR Node with explicit parameters
(``languages``/``dpi``) and optionally the post-OCR LLM analysis with the
standard or a custom prompt. Nothing is written to the database; the only
side effect is a temporary copy of the upload kept for traceability.

The OCR-node submission/polling is re-implemented here (rather than imported
from :mod:`backend.api.routes.uploads`) for one reason only: this route must
send ``lang``/``dpi`` as *form fields*, which the intake helper does not.
The request/response shape is taken from ``uploads._ocr_node_submit`` /
``uploads._ocr_node_poll`` — see those functions for the shared contract.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from backend.ai.document_analysis import DocumentAnalyzer
from backend.ai.document_analysis.prompt import SYSTEM_PROMPT, build_user_prompt
from backend.ai.task_config import load_task_ai_config
from backend.api.dependencies import TenantContext, get_active_tenant_context
from backend.core.native_text import native_text
from backend.core.logging import get_logger

logger = get_logger("ai")

router = APIRouter(prefix="/ocr/lab", tags=["OCR Lab"])

#: OCR Node base URL — mirrors ``uploads.OCR_NODE_URL`` (same env, same default).
OCR_NODE_URL = os.environ.get("OCR_NODE_URL", "http://127.0.0.1:8001/api/v1")
OCR_POLL_INTERVAL = 3
OCR_MAX_RETRIES = 120  # 6 мин (первый запуск — загрузка модели на GPU)

#: Temporary sandbox directory. Read at call time (not captured) so tests can
#: point ``OCR_LAB_DIR`` at a fixture directory.
OCR_LAB_DIR = os.environ.get(
    "OCR_LAB_DIR", "/home/xiag/.hermes/cache/scratch/ocr-lab"
)

#: Anything that is not a safe filename character. Cyrillic is transliterated
#: away on purpose: the token, not the name, is the identity of the file.
_UNSAFE_FILENAME = re.compile(r"[^0-9A-Za-z._-]+")

#: Marker the ``GET /ocr/lab/prompt`` template uses for the document text.
TEXT_PLACEHOLDER = "{{text}}"

#: ``GET /ocr/lab/prompt`` stays within roughly this many characters.
_PROMPT_MAX_CHARS = 40000


class OcrLabResponse(BaseModel):
    """Ответ песочницы: результат OCR и, при запросе, LLM-анализ."""

    token: str
    filename: str
    text: str
    pages: int
    ocr_confidence: float | None = None
    ocr_ms: int
    analysis: dict | None = None
    llm_ms: int | None = None
    model: str | None = None
    warnings: list[str] = Field(default_factory=list)


class OcrLabPromptResponse(BaseModel):
    prompt: str


# ── filename / temp-file helpers ─────────────────────────────────────────────


def _sanitize_filename(name: str) -> str:
    """Reduce an uploaded name to a safe basename (no paths, no exotic chars).

    The original name is attacker-controlled: strip directory components, drop
    every character outside ``[0-9A-Za-z._-]`` (which also removes a leading
    ``..`` path traversal after the ``strip`` below), and fall back to a
    constant when nothing survives.
    """
    base = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    safe = _UNSAFE_FILENAME.sub("_", base).strip("._-")
    return safe or "document"


def _lab_token() -> str:
    """A fresh sandbox token: a UUID rendered as a string."""
    return str(uuid.uuid4())


def _lab_path(token: str, original_name: str) -> Path:
    """Temporary path: ``<token>__<sanitized original name>`` under OCR_LAB_DIR."""
    return Path(OCR_LAB_DIR) / f"{token}__{_sanitize_filename(original_name)}"


def _save_temp(token: str, original_name: str, content: bytes) -> Path:
    """Persist the upload under its token; returns the written path."""
    target = _lab_path(token, original_name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


# ── OCR Node client ──────────────────────────────────────────────────────────


def _safe_json(resp) -> dict:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _node_echoes_params(data: dict, lang: str, dpi: int) -> bool:
    """True when the node confirms the OCR parameters it was sent.

    A node that ignores unknown form fields answers 202 without echoing them;
    that is not an error, but the operator is told the parameters could not be
    confirmed.
    """
    params = data.get("params")
    if not isinstance(params, dict):
        params = {}
    echoed_lang = data.get("lang") or data.get("languages") or params.get("lang")
    echoed_dpi = data.get("dpi") or params.get("dpi")
    return echoed_lang is not None or echoed_dpi is not None


async def _ocr_submit(
    file_content: bytes, filename: str, lang: str, dpi: int
) -> tuple[str, list[str]]:
    """Send the file to OCR Node with ``lang``/``dpi``; return (job_id, warnings).

    Mirrors ``uploads._ocr_node_submit`` (same endpoint, same 202 contract).
    An OCR node that rejects or ignores the extra form fields never fails the
    request: the job is retried without them and a warning is recorded.
    """
    import httpx

    warnings: list[str] = []
    form = {"lang": lang or "rus+eng", "dpi": str(int(dpi))}
    try:
        async with httpx.AsyncClient(timeout=10, proxy=None, trust_env=False) as client:
            resp = await client.post(
                f"{OCR_NODE_URL}/jobs",
                files={"file": (filename, file_content)},
                data=form,
            )
            if resp.status_code == 202:
                data = _safe_json(resp)
                job_id = data.get("job_id")
                if not job_id:
                    raise HTTPException(status_code=502, detail="OCR_NODE_NO_JOB_ID")
                if not _node_echoes_params(data, lang, dpi):
                    warnings.append("ocr_node_ignored_ocr_parameters")
                return job_id, warnings

            if resp.status_code in (400, 415, 422):
                # The node refused the extra fields (unsupported): resend the way
                # the intake route does and keep the lab usable.
                warnings.append("ocr_node_ignored_ocr_parameters")
                resp = await client.post(
                    f"{OCR_NODE_URL}/jobs", files={"file": (filename, file_content)}
                )
                if resp.status_code == 202:
                    job_id = _safe_json(resp).get("job_id")
                    if job_id:
                        return job_id, warnings

            logger.warning(
                "ocr_lab_submit_failed", status=resp.status_code, body=resp.text[:200]
            )
            raise HTTPException(
                status_code=502,
                detail=f"OCR_NODE_SUBMIT_FAILED: {resp.status_code}",
            )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 — unreachable node is a 503, not a traceback
        logger.warning("ocr_lab_node_unreachable", error=str(e)[:200])
        raise HTTPException(status_code=503, detail="OCR_NODE_UNREACHABLE") from e


async def _ocr_poll(job_id: str) -> dict:
    """Poll OCR Node to completion; return the raw completed job payload.

    Mirrors ``uploads._ocr_node_poll`` (same status vocabulary), but keeps the
    whole payload so the sandbox can report ``page_count`` and confidence.
    """
    import httpx

    async with httpx.AsyncClient(timeout=10, proxy=None, trust_env=False) as client:
        for _ in range(OCR_MAX_RETRIES):
            await asyncio.sleep(OCR_POLL_INTERVAL)
            try:
                resp = await client.get(f"{OCR_NODE_URL}/jobs/{job_id}")
            except Exception as e:  # noqa: BLE001 — a transient poll error is retried
                logger.warning("ocr_lab_poll_error", error=str(e)[:200])
                continue
            if resp.status_code != 200:
                continue
            data = _safe_json(resp)
            status = data.get("status", "")
            if status in ("completed", "need_review"):
                return data
            if status == "failed":
                logger.error("ocr_lab_node_failed", error=str(data.get("error", ""))[:200])
                raise HTTPException(
                    status_code=502,
                    detail=f"OCR_NODE_FAILED: {data.get('error', '')}"[:200],
                )
    logger.warning("ocr_lab_poll_timeout", job_id=job_id)
    raise HTTPException(status_code=504, detail="OCR_NODE_TIMEOUT")


def _parse_ocr_payload(payload: dict | None) -> dict[str, Any]:
    """Extract ``text``/``pages``/``ocr_confidence`` from an OCR Node job.

    Shape follows the intake route: text lives in
    ``normalized_document.raw_text``, the page count in
    ``normalized_document.page_count`` and the overall confidence in
    ``normalized_document.confidence.overall_confidence``. Missing or
    malformed values degrade to ``""``/``0``/``None`` — the sandbox reports
    what the node returned instead of guessing.
    """
    data = payload or {}
    nd = data.get("normalized_document")
    if not isinstance(nd, dict):
        nd = {}

    text = nd.get("raw_text")
    if text is None:
        text = data.get("raw_text")
    text = "" if text is None else str(text)

    raw_pages = nd.get("page_count")
    try:
        pages = int(raw_pages) if raw_pages is not None else 0
    except (TypeError, ValueError):
        pages = 0

    confidence = nd.get("confidence")
    ocr_confidence: float | None = None
    if isinstance(confidence, dict):
        value = confidence.get("overall_confidence")
        try:
            ocr_confidence = float(value) if value is not None else None
        except (TypeError, ValueError):
            ocr_confidence = None
    elif isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        ocr_confidence = float(confidence)

    return {"text": text, "pages": pages, "ocr_confidence": ocr_confidence}


# ── prompt helpers ───────────────────────────────────────────────────────────


def _typical_prompt() -> str:
    """A ready-to-edit post-OCR prompt (SYSTEM_PROMPT + user-message template).

    Usable as ``analyze(prompt_override=...)``: the ``{{text}}`` marker is where
    the OCR text is substituted. The prompt is the pipeline's own prompt, whole:
    trimming it to a few thousand characters cut rules out of the middle (the
    object attributes among them) and the lab then produced a worse analysis than
    production — 2 parties instead of 4 on the same contract.
    """
    return SYSTEM_PROMPT.rstrip() + "\n\n" + build_user_prompt(TEXT_PLACEHOLDER)


def _compose_prompt(template: str, text: str) -> str:
    """Fill a prompt template with the OCR text.

    ``{{text}}`` (or ``{text}``) is substituted in place; a template without a
    marker gets the text appended between ``<<<``/``>>>`` markers, matching the
    standard user template in :mod:`backend.ai.document_analysis.prompt`.
    """
    body = template or ""
    if TEXT_PLACEHOLDER in body:
        return body.replace(TEXT_PLACEHOLDER, text or "")
    if "{text}" in body:
        return body.replace("{text}", text or "")
    return body + "\n\nТекст документа:\n<<<\n" + (text or "") + "\n>>>"


# ── endpoints ────────────────────────────────────────────────────────────────


@router.post("", response_model=OcrLabResponse)
async def ocr_lab_recognize(
    file: UploadFile = File(...),
    languages: str = Form("rus+eng"),
    dpi: int = Form(300),
    use_llm: bool = Form(False),
    prompt: str = Form(""),
    document_type_hint: str = Form(""),
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> OcrLabResponse:
    """Recognise one document without touching the database.

    The authenticated tenant is required (same dependency as the intake route)
    but only proves identity — the sandbox is deliberately *not* bound to an
    organization or company, and nothing is persisted except the temporary
    file under ``OCR_LAB_DIR``.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    original_name = file.filename
    token = _lab_token()
    try:
        _save_temp(token, original_name, content)
    except OSError as e:
        logger.warning("ocr_lab_temp_save_failed", error=str(e)[:200])
        raise HTTPException(status_code=500, detail="TEMP_SAVE_FAILED") from e

    warnings: list[str] = []

    # Текстовый файл несёт текст сам: Tesseract вернул бы для него пустоту.
    text_from_file = native_text(content, original_name)
    if text_from_file is not None:
        ocr_ms = 0
        pages = 1
        ocr_confidence: float | None = 1.0
        text = text_from_file
        warnings.append("native_text_used")
    else:
        ocr_started = time.monotonic()
        job_id, submit_warnings = await _ocr_submit(content, original_name, languages, dpi)
        warnings.extend(submit_warnings)
        payload = await _ocr_poll(job_id)
        ocr_ms = int((time.monotonic() - ocr_started) * 1000)

        parsed = _parse_ocr_payload(payload)
        text = parsed["text"]
        pages = parsed["pages"]
        ocr_confidence = parsed["ocr_confidence"]

    analysis: dict | None = None
    llm_ms: int | None = None
    model: str | None = None
    if use_llm:
        llm_started = time.monotonic()
        try:
            task_config = await load_task_ai_config("post_ocr")
            override = _compose_prompt(prompt, text) if prompt.strip() else None
            result = await DocumentAnalyzer(task_config=task_config).analyze(
                text,
                filename=original_name,
                doc_type_hint=document_type_hint,
                page_count=parsed["pages"],
                prompt_override=override,
            )
            analysis = result.to_json_dict()
            model = result.model or None
        except Exception as e:  # noqa: BLE001 — the OCR result is still returned
            logger.warning("ocr_lab_llm_failed", error=str(e)[:300])
            warnings.append(f"llm_analysis_failed: {type(e).__name__}")
        finally:
            llm_ms = int((time.monotonic() - llm_started) * 1000)

    logger.info(
        "ocr_lab_done",
        token=token,
        pages=pages,
        use_llm=use_llm,
        analysis=analysis is not None,
        native_text=text_from_file is not None,
    )
    return OcrLabResponse(
        token=token,
        filename=original_name,
        text=text,
        pages=pages,
        ocr_confidence=ocr_confidence,
        ocr_ms=ocr_ms,
        analysis=analysis,
        llm_ms=llm_ms,
        model=model,
        warnings=warnings,
    )


@router.get("/prompt", response_model=OcrLabPromptResponse)
async def ocr_lab_prompt(
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> OcrLabPromptResponse:
    """Return the typical post-OCR prompt (editable, ``{{text}}`` marker)."""
    return OcrLabPromptResponse(prompt=_typical_prompt())
