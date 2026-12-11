"""Per-task LLM call parameters.

Every LLM-backed task declares its own call profile (max_tokens, temperature,
thinking, timeout) so one Qwen endpoint can serve several very different jobs:
field extraction wants a short deterministic JSON answer, while reasoning tasks
may want the chain of thought and a bigger budget.

Resolution order for each key (first non-empty wins):

1. task override from settings — ``LLM_<TASK>_<KEY>`` (e.g. ``LLM_DOC_ANALYSIS_MAX_TOKENS``)
2. task default declared in :data:`TASK_DEFAULTS`
3. global default from settings — ``LLM_DEFAULT_<KEY>``

Values are read from ``Settings`` (so ``.env`` and real environment variables both
work) and can be changed without touching code. Legacy keys are still honoured as
a fallback for the tasks that had them before this module existed
(``DOC_ANALYSIS_TIMEOUT_S``, ``DOC_ANALYSIS_MIN_CONFIDENCE`` is routing, not a call).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

#: Per-task profile defaults. Keys must exist in ``LLMCallParams``.
TASK_DEFAULTS: dict[str, dict[str, Any]] = {
    # Post-OCR document analysis: strict JSON of ~5-6k tokens for a full ДКП,
    # temperature 0 for reproducibility, thinking off so the answer is not
    # truncated by reasoning_content. The timeout must cover prefill (~200 s for
    # a 13k-char ДКП on this CPU host) plus decode (~1.3-2k tokens at 6-9 tok/s),
    # so 600 s was too tight; the panel profile ai.post_ocr.timeout_s overrides.
    "doc_analysis": {
        "max_tokens": 8192,
        "temperature": 0.0,
        "enable_thinking": False,
        "timeout_s": 900.0,
    },
}

#: Legacy setting names kept as fallbacks for a task key.
_LEGACY_KEYS: dict[str, dict[str, str]] = {
    "doc_analysis": {"timeout_s": "DOC_ANALYSIS_TIMEOUT_S"},
}


_FIELDS: tuple[str, ...] = ("max_tokens", "temperature", "enable_thinking", "timeout_s")


@dataclass(frozen=True)
class LLMCallParams:
    """One resolved call profile."""

    max_tokens: int
    temperature: float
    enable_thinking: bool
    timeout_s: float

    def as_kwargs(self) -> dict[str, Any]:
        return {
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "enable_thinking": self.enable_thinking,
        }


def _task_setting(task: str, key: str, config: Any) -> Any:
    value = getattr(config, f"LLM_{task.upper()}_{key.upper()}", None)
    if value is None:
        legacy = _LEGACY_KEYS.get(task, {}).get(key)
        if legacy:
            value = getattr(config, legacy, None)
    return value


def _global_setting(key: str, config: Any) -> Any:
    return getattr(config, f"LLM_DEFAULT_{key.upper()}", None)


def get_llm_params(task: str, config: Any | None = None) -> LLMCallParams:
    """Resolve the call profile for ``task``.

    ``config`` defaults to the application settings; passing a mapping-like or
    attribute-style object is supported for tests.
    """
    defaults = TASK_DEFAULTS.get(task)
    if defaults is None:
        raise KeyError(f"unknown LLM task: {task!r} (known: {sorted(TASK_DEFAULTS)})")
    if config is None:
        from backend.config import settings as config  # local import: keep import graph light

    resolved: dict[str, Any] = {}
    for key in _FIELDS:
        value = _task_setting(task, key, config)
        if value is None:
            value = defaults.get(key)
        if value is None:
            value = _global_setting(key, config)
        resolved[key] = value

    return LLMCallParams(
        max_tokens=int(resolved["max_tokens"]),
        temperature=float(resolved["temperature"]),
        enable_thinking=bool(resolved["enable_thinking"]),
        timeout_s=float(resolved["timeout_s"]),
    )


def describe(llm_params: LLMCallParams) -> Mapping[str, Any]:
    """JSON-friendly view for logs and diagnostics."""
    return {
        "max_tokens": llm_params.max_tokens,
        "temperature": llm_params.temperature,
        "enable_thinking": llm_params.enable_thinking,
        "timeout_s": llm_params.timeout_s,
    }
