"""Qwen provider — OpenAI-compatible endpoint (llama.cpp / vLLM / SGLang).

Used by the document-analysis stage.  Local servers usually need no API key and
may reject ``response_format``; the client therefore degrades gracefully instead
of failing the whole analysis.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import urlparse

import httpx

from backend.ai.providers.base import AIProvider, AIProviderResponse
from backend.config import settings
from backend.core.logging import get_logger

logger = get_logger("integration")


class QwenUnavailable(RuntimeError):
    """Endpoint unreachable, timed out, or returned a non-2xx status."""


class QwenProvider(AIProvider):
    def __init__(
        self,
        endpoint: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        enable_thinking: bool | None = None,
    ):
        self._endpoint = (endpoint or settings.AI_QWEN_ENDPOINT).rstrip("/")
        self._model = model or settings.AI_QWEN_MODEL
        self._api_key = settings.AI_QWEN_API_KEY if api_key is None else api_key
        self._timeout = timeout or settings.AI_QWEN_TIMEOUT_S
        self._enable_thinking = (
            settings.AI_QWEN_ENABLE_THINKING if enable_thinking is None else enable_thinking
        )

    @property
    def name(self) -> str:
        return "qwen"

    @property
    def model_name(self) -> str:
        return self._model

    def estimate_cost(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> float:
        return 0.0  # self-hosted

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                resp = await client.get(f"{self._endpoint}/models", headers=self._headers())
            return resp.status_code == 200
        except Exception:
            return False

    def _is_local_endpoint(self) -> bool:
        host = (urlparse(self._endpoint).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def chat(
        self,
        prompt: str = "",
        system_prompt: str = "",
        max_tokens: int = 2048,
        temperature: float = 0.3,
        correlation_id: str = "",
        json_mode: bool = False,
        enable_thinking: bool | None = None,
        timeout: float | None = None,
    ) -> AIProviderResponse:
        thinking = self._enable_thinking if enable_thinking is None else enable_thinking
        client_timeout = timeout or self._timeout
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload: dict = {
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if self._is_local_endpoint():
            # Reuse the server-side KV cache for the unchanged prompt prefix
            # (system rules + schema). Without it every call re-prefills the whole
            # document, which dominates wall time on a CPU host. Hosted gateways
            # (NVIDIA) reject this llama.cpp-only field with HTTP 422.
            payload["cache_prompt"] = True
        if not thinking:
            # Qwen3/4 chat template: без этого флага модель тратит весь max_tokens
            # на reasoning_content, а JSON-ответа нет — вызов упирается в timeout_s.
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=client_timeout, trust_env=False) as client:
                resp = await client.post(
                    f"{self._endpoint}/chat/completions", json=payload, headers=self._headers()
                )
                if resp.status_code in (400, 422) and (
                    "response_format" in payload or "chat_template_kwargs" in payload
                    or "cache_prompt" in payload
                ):
                    # Older llama.cpp builds and hosted gateways reject
                    # response_format, chat_template_kwargs and/or cache_prompt;
                    # retry plainly.
                    payload.pop("response_format", None)
                    payload.pop("chat_template_kwargs", None)
                    payload.pop("cache_prompt", None)
                    resp = await client.post(
                        f"{self._endpoint}/chat/completions", json=payload, headers=self._headers()
                    )
        except httpx.TimeoutException as e:
            raise QwenUnavailable(f"timeout after {self._timeout}s") from e
        except httpx.HTTPError as e:
            raise QwenUnavailable(f"transport error: {e}") from e

        latency_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code >= 400:
            raise QwenUnavailable(f"HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            body = resp.json()
            choice = body["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as e:
            raise QwenUnavailable("malformed chat completion response") from e

        usage = body.get("usage") or {}
        # Kept for the dev-only raw-answer dump in the document-analysis stage;
        # nothing in the response path reads it.
        self.last_raw_answer = content
        self.last_raw_meta = {
            "finish_reason": choice.get("finish_reason") or "",
            "latency_ms": latency_ms,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }
        return AIProviderResponse(
            content=content,
            provider="qwen",
            model_name=body.get("model") or self._model,
            task_type="extraction",
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            latency_ms=latency_ms,
            finish_reason=choice.get("finish_reason") or "",
            correlation_id=correlation_id,
        )

    async def chat_json(
        self,
        prompt: str,
        system_prompt: str,
        max_tokens: int = 8192,
        temperature: float = 0.0,
        enable_thinking: bool | None = None,
        timeout: float | None = None,
    ) -> dict:
        """Chat and return parsed JSON, repairing the usual model noise."""
        response = await self.chat(
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=True,
            enable_thinking=enable_thinking,
            timeout=timeout,
        )
        return parse_json_content(response.content)


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_content(content: str) -> dict:
    text = (content or "").strip()
    m = _JSON_FENCE.search(text)
    if m:
        text = m.group(1).strip()
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start:end + 1]
        try:
            value = json.loads(candidate)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass
        # Common repair: trailing commas before a closing brace/bracket.
        repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
        try:
            value = json.loads(repaired)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError as e:
            raise QwenUnavailable(f"model returned invalid JSON: {e}") from e
    raise QwenUnavailable("model returned no JSON object")
