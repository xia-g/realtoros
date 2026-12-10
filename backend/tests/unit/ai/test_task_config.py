"""Per-task AI configuration: registry keys and the provider factory."""

from __future__ import annotations

import pytest

from backend.ai import task_config
from backend.ai.task_config import (
    BUSINESS,
    POST_OCR,
    TaskAIConfig,
    build_provider,
    get_task_ai_config,
)
from backend.core.settings.registry import REGISTRY


def test_task_profiles_declared_in_registry() -> None:
    for task in (POST_OCR, BUSINESS):
        for field in (
            "enabled",
            "provider",
            "model",
            "endpoint",
            "api_key",
            "max_tokens",
            "temperature",
            "timeout_s",
        ):
            key = f"ai.{task}.{field}"
            assert key in REGISTRY, key
    assert REGISTRY["ai.post_ocr.api_key"].secret
    assert REGISTRY["ai.business.api_key"].secret


def test_unknown_task_profile_rejected() -> None:
    import asyncio

    with pytest.raises(ValueError):
        asyncio.run(get_task_ai_config(None, "billing"))


def test_build_provider_qwen_uses_endpoint() -> None:
    cfg = TaskAIConfig(
        task=POST_OCR,
        enabled=True,
        provider="qwen",
        model="qwen4",
        endpoint="http://127.0.0.1:8088/v1",
        api_key="",
        max_tokens=1024,
        temperature=0.0,
        timeout_s=90,
    )
    provider = build_provider(cfg)
    assert provider is not None
    from backend.ai.providers.qwen import QwenProvider

    assert isinstance(provider, QwenProvider)


def test_build_provider_openai_and_rejects_unknown() -> None:
    online = TaskAIConfig(
        task=BUSINESS,
        enabled=True,
        provider="openai",
        model="gpt-x",
        endpoint="",
        api_key="",
        max_tokens=512,
        temperature=0.2,
        timeout_s=30,
    )
    assert build_provider(online) is not None
    bad = TaskAIConfig(
        task=BUSINESS, enabled=True, provider="claude", model="x", endpoint="",
        api_key="", max_tokens=1, temperature=0.0, timeout_s=5,
    )
    with pytest.raises(ValueError):
        build_provider(bad)


def test_cache_invalidation() -> None:
    task_config._cache["business"] = (0.0, None)  # type: ignore[assignment]
    task_config.invalidate_task_ai_config()
    assert task_config._cache == {}
