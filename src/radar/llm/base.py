"""The one interface the rest of the app uses to talk to a language model.

Rule for every caller: the model returns *words*, never numbers. Numbers travel as
placeholders ({F1}, {F2}, ...) that `radar.narrate.placeholders` fills from SQL
results. If a call fails for any reason, `LLMResult.ok` is False and the caller
uses its template wording instead, so the demo never breaks on a network problem.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from radar.config import Effort

ResultSource = Literal["live", "cache", "none"]


class LLMRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    purpose: str  # short label for logs and the cache, e.g. "alert_explanation"
    system: str
    prompt: str
    effort: Effort = "medium"
    max_tokens: int = 8000


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    output: T | None
    source: ResultSource
    provider: str
    model: str
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.output is not None


class LLMClient(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        """Return an instance of `schema`, or a result with ok == False."""
        ...
