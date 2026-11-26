"""Claude adapter, for the Anthropic API and for Claude on Microsoft Foundry (Azure)."""

from __future__ import annotations

import logging
import time
from typing import Any

import anthropic
import pydantic
from pydantic import BaseModel

from radar.llm.base import LLMRequest, LLMResult

log = logging.getLogger(__name__)

# On a safety decline the API re-runs the request on a fallback model it picks.
# Server-side fallbacks exist on the Anthropic API only, not on Foundry.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeClient:
    def __init__(
        self,
        client: anthropic.Anthropic | anthropic.AnthropicFoundry,
        model: str,
        provider: str,
        server_fallbacks: bool,
    ) -> None:
        self._client = client
        self._model = model
        self._provider = provider
        self._server_fallbacks = server_fallbacks

    @classmethod
    def for_anthropic(cls, api_key: str, model: str, timeout_s: float) -> ClaudeClient:
        client = anthropic.Anthropic(api_key=api_key, timeout=timeout_s, max_retries=2)
        return cls(client, model, provider="anthropic", server_fallbacks=True)

    @classmethod
    def for_foundry(cls, api_key: str, resource: str, model: str, timeout_s: float) -> ClaudeClient:
        client = anthropic.AnthropicFoundry(
            api_key=api_key, resource=resource, timeout=timeout_s, max_retries=2
        )
        return cls(client, model, provider="foundry", server_fallbacks=False)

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

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        try:
            response = self._client.beta.messages.parse(
                model=self._model,
                max_tokens=request.max_tokens,
                system=request.system,
                messages=[{"role": "user", "content": request.prompt}],
                output_format=schema,
                output_config={"effort": request.effort},
                betas=[_FALLBACK_BETA] if self._server_fallbacks else anthropic.omit,
                fallbacks="default" if self._server_fallbacks else anthropic.omit,
            )
        except anthropic.AuthenticationError:
            return self._fail("the API rejected the key (401): check ANTHROPIC_API_KEY", started)
        except anthropic.PermissionDeniedError:
            return self._fail("API key has no access to this model", started)
        except anthropic.NotFoundError:
            return self._fail(f"model or endpoint not found: {self._model}", started)
        except anthropic.RateLimitError:
            return self._fail("rate limited", started)
        except anthropic.APIStatusError as exc:
            return self._fail(f"API error {exc.status_code}", started)
        except anthropic.APIConnectionError:
            return self._fail("no connection to the API", started)
        except pydantic.ValidationError as exc:
            return self._fail(f"output did not match schema: {exc.error_count()} errors", started)

        if response.stop_reason == "refusal":
            return self._fail("model declined the request", started)
        if response.stop_reason == "max_tokens":
            return self._fail("output cut off at max_tokens", started)
        parsed = response.parsed_output
        if parsed is None:
            return self._fail("no structured output returned", started)

        latency = int((time.perf_counter() - started) * 1000)
        log.info(
            "LLM %s ok: %s in / %s out tokens, %s ms (%s)",
            request.purpose,
            response.usage.input_tokens,
            response.usage.output_tokens,
            latency,
            response._request_id,
        )
        return LLMResult(
            output=parsed,
            source="live",
            provider=self._provider,
            model=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=latency,
        )
