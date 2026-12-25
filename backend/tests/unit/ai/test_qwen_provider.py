import httpx
import pytest

from backend.ai.providers import qwen as qwen_module
from backend.ai.providers.qwen import QwenProvider


class _Resp:
    def __init__(self, status_code: int, content: str = "ok"):
        self.status_code = status_code
        self._content = content
        self.text = "{}" if status_code < 400 else '{"error":{"message":"rejected"}}'

    def json(self):
        return {
            "model": "qwen-test",
            "choices": [{"message": {"content": self._content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }


class _Client:
    def __init__(self, responses, calls):
        self._responses = list(responses)
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        self._calls.append(dict(json))
        return self._responses.pop(0)


def _patch(monkeypatch, responses):
    calls = []
    monkeypatch.setattr(
        qwen_module.httpx, "AsyncClient", lambda *a, **k: _Client(responses, calls)
    )
    return calls


@pytest.mark.asyncio
async def test_remote_endpoint_does_not_send_llama_cpp_cache_prompt(monkeypatch):
    calls = _patch(monkeypatch, [_Resp(200)])
    provider = QwenProvider(
        endpoint="https://integrate.api.nvidia.com/v1",
        model="qwen/qwen4-35b-a3b",
        api_key="test-key",
        enable_thinking=False,
    )
    await provider.chat(prompt="вопрос", system_prompt="система")
    assert "cache_prompt" not in calls[0]
    assert calls[0]["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.asyncio
async def test_local_endpoint_keeps_cache_prompt(monkeypatch):
    calls = _patch(monkeypatch, [_Resp(200)])
    provider = QwenProvider(endpoint="http://127.0.0.1:8088/v1", model="qwen4")
    await provider.chat(prompt="вопрос")
    assert calls[0]["cache_prompt"] is True


@pytest.mark.asyncio
async def test_422_retries_without_optional_fields(monkeypatch):
    calls = _patch(monkeypatch, [_Resp(422), _Resp(200, "готово")])
    provider = QwenProvider(
        endpoint="https://integrate.api.nvidia.com/v1",
        model="qwen/qwen4-35b-a3b",
        api_key="test-key",
        enable_thinking=False,
    )
    response = await provider.chat(prompt="вопрос")
    assert response.content == "готово"
    assert len(calls) == 2
    assert "chat_template_kwargs" in calls[0]
    assert "chat_template_kwargs" not in calls[1]
    assert "cache_prompt" not in calls[1]


@pytest.mark.asyncio
async def test_422_without_optional_fields_still_raises(monkeypatch):
    _patch(monkeypatch, [_Resp(422)])
    provider = QwenProvider(
        endpoint="https://integrate.api.nvidia.com/v1",
        model="qwen/qwen4-35b-a3b",
        api_key="test-key",
        enable_thinking=True,
    )
    with pytest.raises(qwen_module.QwenUnavailable, match="HTTP 422"):
        await provider.chat(prompt="вопрос")
