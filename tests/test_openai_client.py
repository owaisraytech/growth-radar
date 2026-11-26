"""OpenAI adapter tests with a fake SDK client: no network, no key."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx2
import openai
import pytest
from pydantic import BaseModel

from radar.llm.base import LLMRequest
from radar.llm.openai_client import OpenAIClient


class Wording(BaseModel):
    headline: str


REQUEST = LLMRequest(purpose="test", system="be brief", prompt="say hi", effort="low")
_HTTP_REQUEST = httpx2.Request("POST", "https://example.invalid/v1/responses")


def _status_error(cls: type[openai.APIStatusError], status: int, message: str, code: str | None):
    # The SDK passes the inner "error" object as the body, as done here.
    body = {"message": message, "code": code}
    return cls(message, response=httpx2.Response(status, request=_HTTP_REQUEST), body=body)


def _response(
    parsed: BaseModel | None = None,
    status: str = "completed",
    incomplete_reason: str | None = None,
    refusal: bool = False,
):
    part = SimpleNamespace(type="refusal" if refusal else "output_text")
    return SimpleNamespace(
        status=status,
        incomplete_details=SimpleNamespace(reason=incomplete_reason) if incomplete_reason else None,
        output=[SimpleNamespace(type="message", content=[part])],
        output_parsed=parsed,
        usage=SimpleNamespace(input_tokens=12, output_tokens=4),
        model="gpt-5.5-2026-04-23",
        _request_id="req_test",
    )


class _FakeResponses:
    """Returns or raises the queued items in order and records every call."""

    def __init__(self, *outcomes: Any):
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _client(responses: _FakeResponses) -> OpenAIClient:
    fake = SimpleNamespace(responses=responses)
    return OpenAIClient(fake, "gpt-5.5")  # type: ignore[arg-type]


def test_success_sends_schema_instructions_effort_and_no_storage():
    responses = _FakeResponses(_response(Wording(headline="hi")))
    result = _client(responses).generate(REQUEST, Wording)

    assert result.ok and result.output == Wording(headline="hi")
    assert (result.input_tokens, result.output_tokens) == (12, 4)
    call = responses.calls[0]
    assert call["text_format"] is Wording
    assert call["instructions"] == "be brief"
    assert call["input"] == "say hi"
    assert call["reasoning"] == {"effort": "low"}
    assert call["store"] is False


def test_model_without_reasoning_is_retried_once_then_remembered():
    rejected = _status_error(
        openai.BadRequestError,
        400,
        "Unsupported parameter: 'reasoning.effort' is not supported with this model.",
        "unsupported_parameter",
    )
    responses = _FakeResponses(
        rejected, _response(Wording(headline="a")), _response(Wording(headline="b"))
    )
    client = _client(responses)

    assert client.generate(REQUEST, Wording).ok
    assert client.generate(REQUEST, Wording).ok
    assert [c["reasoning"] is openai.omit for c in responses.calls] == [False, True, True]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_status_error(openai.AuthenticationError, 401, "bad key", None), "OPENAI_API_KEY"),
        (_status_error(openai.RateLimitError, 429, "quota", "insufficient_quota"), "no credits"),
        (_status_error(openai.RateLimitError, 429, "slow down", "rate_limit_exceeded"), "rate"),
        (_status_error(openai.NotFoundError, 404, "nope", None), "model not found: gpt-5.5"),
        (openai.APIConnectionError(request=_HTTP_REQUEST), "no connection"),
    ],
)
def test_errors_become_failures_with_plain_messages(error: Exception, expected: str):
    result = _client(_FakeResponses(error)).generate(REQUEST, Wording)
    assert not result.ok and result.error is not None and expected in result.error


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (_response(status="incomplete", incomplete_reason="max_output_tokens"), "incomplete"),
        (_response(refusal=True), "declined"),
        (_response(parsed=None), "no structured output"),
    ],
)
def test_unusable_responses_are_failures(response: Any, expected: str):
    result = _client(_FakeResponses(response)).generate(REQUEST, Wording)
    assert not result.ok and result.error is not None and expected in result.error
