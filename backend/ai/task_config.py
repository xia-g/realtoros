"""Per-task LLM configuration resolved from the platform settings registry.

Two task profiles exist:

- ``post_ocr`` — document analysis right after OCR (intake pipeline);
- ``business`` — every other model call (chat, classification, extraction,
  RAG, summarisation).

Each profile carries its own provider choice (``qwen`` = OpenAI-compatible
endpoint, so it covers both a local llama.cpp/vLLM server and any online one;
``deepseek`` and ``openai`` use their own env credentials), model name,
endpoint URL, API key and call parameters (max_tokens, temperature, timeout).
All of it is editable through the platform settings API and the admin web UI
(``/admin/ai``); nothing is hardcoded per environment.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.settings import get_effective_settings

POST_OCR = "post_ocr"
BUSINESS = "business"
_TASK_PROFILES = (POST_OCR, BUSINESS)

_PROVIDERS = ("qwen", "deepseek", "openai")


@dataclass(frozen=True)
class TaskAIConfig:
    task: str
    enabled: bool
    provider: str
    model: str
    endpoint: str  # "" → local LLM launch host/port (qwen) or provider's env endpoint
    api_key: str  # "" → provider default (env or none)
    max_tokens: int
    temperature: float
    timeout_s: int


async def get_task_ai_config(session, task: str) -> TaskAIConfig:
    """Resolve the AI settings of ``task`` ("post_ocr" | "business")."""
    if task not in _TASK_PROFILES:
        raise ValueError(f"unknown AI task profile: {task!r}")
    values = await get_effective_settings(session)
    prefix = f"ai.{task}."
    provider = str(values[f"{prefix}provider"])
    if provider not in _PROVIDERS:
        provider = "qwen"
    endpoint = str(values[f"{prefix}endpoint"]).strip()
    if not endpoint and provider == "qwen" and values.get("ai.llm.launch_mode", "managed") != "off":
        # The local server is configured from the panel: host/port of its
        # launch settings are the single source for the endpoint as well.
        from backend.ai.llm_launcher import LlmLaunchConfig

        endpoint = LlmLaunchConfig.from_settings(values).base_url + "/v1"
    return TaskAIConfig(
        task=task,
        enabled=bool(values[f"{prefix}enabled"]),
        provider=provider,
        model=str(values[f"{prefix}model"]),
        endpoint=endpoint,
        api_key=str(values[f"{prefix}api_key"]),
        max_tokens=int(values[f"{prefix}max_tokens"]),
        temperature=float(values[f"{prefix}temperature"]),
        timeout_s=int(values[f"{prefix}timeout_s"]),
    )


def build_provider(config: TaskAIConfig):
    """Instantiate the provider a task profile points at.

    The qwen provider is an OpenAI-compatible client, so a non-empty endpoint
    switches the same class between a local server and an online one.
    """
    if config.provider == "qwen":
        from backend.ai.providers.qwen import QwenProvider

        return QwenProvider(
            endpoint=config.endpoint or None,
            model=config.model or None,
            api_key=config.api_key or None,
            timeout=float(config.timeout_s),
        )
    if config.provider == "deepseek":
        from backend.ai.providers.deepseek import DeepSeekProvider

        return DeepSeekProvider()
    if config.provider == "openai":
        from backend.ai.providers.openai_provider import OpenAIProvider

        return OpenAIProvider()
    raise ValueError(f"unknown AI provider: {config.provider!r}")


async def load_task_ai_config(task: str) -> TaskAIConfig:
    """Resolve a task profile with its own short-lived session.

    For callers (uploads pipeline, scripts) that have no SQLAlchemy session
    at hand. Cached for 30 s so per-upload polling does not re-read the
    settings table on every request.
    """
    import time

    global _cache
    now = time.monotonic()
    hit = _cache.get(task)
    if hit and now - hit[0] < 30.0:
        return hit[1]
    from backend.database import async_session_factory

    async with async_session_factory() as session:
        cfg = await get_task_ai_config(session, task)
    _cache[task] = (now, cfg)
    return cfg


def invalidate_task_ai_config() -> None:
    """Drop the cached task configs (called after settings writes)."""
    _cache.clear()


_cache: dict[str, tuple[float, TaskAIConfig]] = {}
