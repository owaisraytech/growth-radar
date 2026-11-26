from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from radar.config import Settings
from radar.llm.base import LLMRequest, LLMResult
from radar.llm.cache import CachedLLMClient, LLMCache, cache_key
from radar.llm.claude import ClaudeClient
from radar.llm.factory import get_llm_client, key_warning


class Wording(BaseModel):
    headline: str


class OtherWording(BaseModel):
    headline: str
    action: str


REQUEST = LLMRequest(purpose="test", system="s", prompt="p", effort="low")


class FakeClient:
    """Stands in for a live provider; counts calls."""

    def __init__(self, output: BaseModel | None = None, error: str | None = None):
        self.output = output
        self.error = error
        self.calls = 0

    @property
    def provider(self) -> str:
        return "fake"

    @property
    def model(self) -> str:
        return "fake-model"

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        self.calls += 1
        if self.output is None:
            return LLMResult(None, "none", "fake", "fake-model", self.error or "failed")
        return LLMResult(
            schema.model_validate(self.output.model_dump()), "live", "fake", "fake-model"
        )


def make(tmp_path: Path, inner, mode="auto") -> CachedLLMClient:
    return CachedLLMClient(inner, LLMCache(tmp_path / "state.sqlite"), mode, "fake-model")


def test_auto_mode_caches_after_first_call(tmp_path: Path):
    inner = FakeClient(Wording(headline="Orders fell {F1}"))
    client = make(tmp_path, inner)

    first = client.generate(REQUEST, Wording)
    second = client.generate(REQUEST, Wording)

    assert first.source == "live" and second.source == "cache"
    assert second.output == Wording(headline="Orders fell {F1}")
    assert inner.calls == 1


def test_offline_mode_never_calls_provider(tmp_path: Path):
    inner = FakeClient(Wording(headline="x"))
    make(tmp_path, inner).generate(REQUEST, Wording)  # warm the cache
    offline = make(tmp_path, inner, mode="offline")

    hit = offline.generate(REQUEST, Wording)
    miss = offline.generate(REQUEST.model_copy(update={"prompt": "new"}), Wording)

    assert hit.source == "cache" and hit.ok
    assert not miss.ok and miss.error is not None and "not cached" in miss.error
    assert inner.calls == 1
    assert "offline" in offline.describe()


def test_live_mode_refreshes_but_falls_back_to_cache(tmp_path: Path):
    make(tmp_path, FakeClient(Wording(headline="old"))).generate(REQUEST, Wording)

    fresh = make(tmp_path, FakeClient(Wording(headline="new")), mode="live")
    assert fresh.generate(REQUEST, Wording).output == Wording(headline="new")

    broken = make(tmp_path, FakeClient(error="no connection"), mode="live")
    result = broken.generate(REQUEST, Wording)
    assert result.source == "cache" and result.output == Wording(headline="new")


def test_failure_without_cache_is_not_ok(tmp_path: Path):
    result = make(tmp_path, FakeClient(error="rate limited")).generate(REQUEST, Wording)
    assert not result.ok and result.error == "rate limited"


def test_cache_key_depends_on_model_request_and_schema():
    base = cache_key("m", REQUEST, Wording)
    assert base == cache_key("m", REQUEST, Wording)
    assert base != cache_key("m2", REQUEST, Wording)
    assert base != cache_key("m", REQUEST.model_copy(update={"effort": "high"}), Wording)
    assert base != cache_key("m", REQUEST, OtherWording)


def _settings(tmp_path: Path, **kw: Any) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data", llm_mode="auto", **kw)  # type: ignore[call-arg]


def test_factory_defaults_to_openai_and_is_offline_without_key(tmp_path: Path):
    client = get_llm_client(_settings(tmp_path))
    assert not client.is_live
    assert client.model == "gpt-5.5"
    assert "OPENAI_API_KEY not set" in client.describe()


def test_factory_openai_with_key_is_live_without_calling(tmp_path: Path):
    client = get_llm_client(_settings(tmp_path, openai_api_key="sk-proj-test"))
    assert client.is_live
    assert client.describe() == "openai | gpt-5.5 | auto"


def test_model_can_be_overridden(tmp_path: Path):
    s = _settings(tmp_path, openai_api_key="sk-proj-test", llm_model="gpt-5.4-mini")
    assert get_llm_client(s).describe() == "openai | gpt-5.4-mini | auto"


def test_factory_anthropic_still_available(tmp_path: Path):
    s = _settings(tmp_path, llm_provider="anthropic", anthropic_api_key="sk-ant-test")
    assert get_llm_client(s).describe() == "anthropic | claude-opus-5-5 | auto"


@pytest.mark.parametrize(
    ("provider", "field", "key", "expected"),
    [
        ("openai", "openai_api_key", "sk-proj-abc", None),
        ("openai", "openai_api_key", "sk-ant-api03-abc", "looks like an Anthropic key"),
        ("openai", "openai_api_key", "hello", "does not look like an OpenAI key"),
        ("anthropic", "anthropic_api_key", "sk-ant-api03-abc", None),
        ("anthropic", "anthropic_api_key", "sk-proj-abc", "looks like an OpenAI key"),
        ("anthropic", "anthropic_api_key", "hello", "does not look like an Anthropic key"),
    ],
)
def test_key_warning_spots_wrong_provider_keys(
    tmp_path: Path, provider: str, field: str, key: str, expected: str | None
):
    warning = key_warning(_settings(tmp_path, llm_provider=provider, **{field: key}))
    if expected is None:
        assert warning is None
    else:
        assert warning is not None and expected in warning and key not in warning


def test_factory_foundry_needs_resource(tmp_path: Path):
    client = get_llm_client(_settings(tmp_path, llm_provider="foundry", foundry_api_key="k"))
    assert not client.is_live
    assert "RADAR_FOUNDRY_RESOURCE" in client.describe()


class _FakeMessages:
    def __init__(self, response=None, exc: Exception | None = None):
        self.response = response
        self.exc = exc
        self.kwargs: dict[str, Any] = {}

    def parse(self, **kwargs: Any):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.response


def _claude(messages: _FakeMessages, server_fallbacks: bool = True) -> ClaudeClient:
    fake = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return ClaudeClient(fake, "claude-opus-5-5", "anthropic", server_fallbacks)  # type: ignore[arg-type]


def _response(stop_reason: str, parsed: BaseModel | None):
    usage = SimpleNamespace(input_tokens=10, output_tokens=5)
    return SimpleNamespace(
        stop_reason=stop_reason,
        parsed_output=parsed,
        usage=usage,
        model="claude-opus-5-5",
        _request_id="req_test",
    )


def test_claude_success_sends_schema_effort_and_fallbacks():
    messages = _FakeMessages(_response("end_turn", Wording(headline="ok")))
    result = _claude(messages).generate(REQUEST, Wording)

    assert result.ok and result.source == "live" and result.output == Wording(headline="ok")
    assert messages.kwargs["output_format"] is Wording
    assert messages.kwargs["output_config"] == {"effort": "low"}
    assert messages.kwargs["fallbacks"] == "default"
    assert messages.kwargs["betas"] == ["server-side-fallback-2026-07-01"]


def test_claude_foundry_omits_server_fallbacks():
    messages = _FakeMessages(_response("end_turn", Wording(headline="ok")))
    _claude(messages, server_fallbacks=False).generate(REQUEST, Wording)
    assert messages.kwargs["fallbacks"] is anthropic.omit
    assert messages.kwargs["betas"] is anthropic.omit


@pytest.mark.parametrize(
    ("stop_reason", "error"),
    [("refusal", "declined"), ("max_tokens", "cut off")],
)
def test_claude_bad_stop_reasons_are_failures(stop_reason: str, error: str):
    result = _claude(_FakeMessages(_response(stop_reason, None))).generate(REQUEST, Wording)
    assert not result.ok and result.error is not None and error in result.error


def test_claude_connection_error_is_a_failure_not_a_crash():
    exc = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://example.invalid"))
    result = _claude(_FakeMessages(exc=exc)).generate(REQUEST, Wording)
    assert not result.ok and result.error == "no connection to the API"
