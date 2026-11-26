"""OpenAI adapter: Responses API with typed structured output."""

from __future__ import annotations

import logging
import time
from typing import Any

import openai
import pydantic
from openai.types.responses import ParsedResponse
from pydantic import BaseModel

from radar.llm.base import LLMRequest, LLMResult

log = logging.getLogger(__name__)


def _refused(response: ParsedResponse[Any]) -> bool:
    for item in response.output:
        if item.type == "message":
            for part in item.content:
                if part.type == "refusal":
                    return True
    return False


class OpenAIClient:
    def __init__(self, client: openai.OpenAI, model: str, provider: str = "openai") -> None:
        self._client = client
        self._model = model
        self._provider = provider
        # Reasoning models accept an effort setting; older models reject it.
        # Learned from the first call that the API turns down.
        self._reasoning_supported: bool | None = None

    @classmethod
    def create(
        cls, api_key: str, model: str, timeout_s: float, base_url: str | None = None
    ) -> OpenAIClient:
        client = openai.OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_s, max_retries=2)
        return cls(client, model)

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    def _fail(self, error: str, started: float) -> LLMResult[Any]:
        latency = int((time.perf_counter() - started) * 1000)
        log.warning("LLM call failed (%s, %s): %s", self._provider, self._model, error)
        return LLMResult(None, "none", self._provider, self._model, error, latency_ms=latency)

    def _call[T: BaseModel](
        self, request: LLMRequest, schema: type[T], with_reasoning: bool
    ) -> ParsedResponse[T]:
        return self._client.responses.parse(
            model=self._model,
            instructions=request.system,
            input=request.prompt,
            text_format=schema,
            max_output_tokens=request.max_tokens,
            reasoning={"effort": request.effort} if with_reasoning else openai.omit,
            store=False,  # do not keep prompts or answers on OpenAI's side
        )

    def _call_with_reasoning_fallback[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> ParsedResponse[T]:
        if self._reasoning_supported is False:
            return self._call(request, schema, with_reasoning=False)
        try:
            response = self._call(request, schema, with_reasoning=True)
        except openai.BadRequestError as exc:
            if self._reasoning_supported is None and "reasoning" in str(exc).lower():
                log.info("Model %s does not take a reasoning effort; retrying without", self._model)
                self._reasoning_supported = False
                return self._call(request, schema, with_reasoning=False)
            raise
        self._reasoning_supported = True
        return response

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        try:
            response = self._call_with_reasoning_fallback(request, schema)
        except openai.AuthenticationError:
            return self._fail("the API rejected the key (401): check OPENAI_API_KEY", started)
        except openai.PermissionDeniedError:
            return self._fail(f"the key has no access to model {self._model}", started)
        except openai.NotFoundError:
            return self._fail(f"model not found: {self._model}", started)
        except openai.RateLimitError as exc:
            if exc.code == "insufficient_quota" or "insufficient_quota" in str(exc):
                return self._fail("no credits on the OpenAI account (insufficient_quota)", started)
            return self._fail("rate limited", started)
        except openai.BadRequestError as exc:
            return self._fail(f"bad request: {exc.message[:200]}", started)
        except openai.APIStatusError as exc:
            return self._fail(f"API error {exc.status_code}", started)
        except openai.APIConnectionError:
            return self._fail("no connection to the API", started)
        except pydantic.ValidationError as exc:
            return self._fail(f"output did not match schema: {exc.error_count()} errors", started)

        if response.status == "incomplete":
            reason = response.incomplete_details.reason if response.incomplete_details else None
            return self._fail(f"output incomplete ({reason or 'unknown reason'})", started)
        if _refused(response):
            return self._fail("model declined the request", started)
        parsed = response.output_parsed
        if parsed is None:
            return self._fail("no structured output returned", started)

        latency = int((time.perf_counter() - started) * 1000)
        usage = response.usage
        input_tokens = usage.input_tokens if usage else 0
        output_tokens = usage.output_tokens if usage else 0
        log.info(
            "LLM %s ok: %s in / %s out tokens, %s ms (%s)",
            request.purpose,
            input_tokens,
            output_tokens,
            latency,
            response._request_id,
        )
        return LLMResult(
            output=parsed,
            source="live",
            provider=self._provider,
            model=response.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency,
        )
