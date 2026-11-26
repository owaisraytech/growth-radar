"""Cache LLM answers in SQLite so the demo runs with the network off.

The cache lives in the app-state file, not in the analytics database, so it
survives every data refresh. The key covers the model, the full request and the
output schema: change any of them and the answer is fetched again.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from radar.config import LLMMode
from radar.llm.base import LLMClient, LLMRequest, LLMResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
    key TEXT PRIMARY KEY,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    request_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


def cache_key(model: str, request: LLMRequest, schema: type[BaseModel]) -> str:
    payload = {
        "model": model,
        "request": request.model_dump(),
        "schema": schema.model_json_schema(),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class LLMCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def get(self, key: str) -> str | None:
        with self._connect() as con:
            row = con.execute("SELECT output_json FROM llm_cache WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key: str, model: str, request: LLMRequest, output: BaseModel) -> None:
        with self._connect() as con:
            con.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?, ?, ?, ?)",
                (
                    key,
                    request.purpose,
                    model,
                    request.model_dump_json(),
                    output.model_dump_json(),
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )

    def count(self) -> int:
        with self._connect() as con:
            row = con.execute("SELECT count(*) FROM llm_cache").fetchone()
        return int(row[0]) if row else 0


class CachedLLMClient:
    """Wraps a live client (or None when offline) with the cache.

    auto:    cache first, then the live client; successful answers are cached.
    offline: cache only. Never touches the network.
    live:    always ask the live client; fall back to the cache if it fails.
    """

    def __init__(
        self,
        inner: LLMClient | None,
        cache: LLMCache,
        mode: LLMMode,
        model: str,
        offline_reason: str | None = None,
    ) -> None:
        self.inner = inner if mode != "offline" else None
        self.cache = cache
        self.mode: LLMMode = mode
        self._model = inner.model if inner else model
        self.offline_reason = offline_reason or ("offline mode" if mode == "offline" else None)

    @property
    def provider(self) -> str:
        return self.inner.provider if self.inner else "none"

    @property
    def model(self) -> str:
        return self._model

    @property
    def is_live(self) -> bool:
        return self.inner is not None

    def describe(self) -> str:
        """One line for the UI footer."""
        if self.inner:
            return f"{self.inner.provider} | {self.model} | {self.mode}"
        return f"offline | cached answers only ({self.offline_reason})"

    def _from_cache[T: BaseModel](self, key: str, schema: type[T]) -> T | None:
        raw = self.cache.get(key)
        if raw is None:
            return None
        try:
            return schema.model_validate_json(raw)
        except ValueError:
            return None  # schema changed since this answer was cached

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        key = cache_key(self.model, request, schema)
        if self.mode != "live":
            cached = self._from_cache(key, schema)
            if cached is not None:
                return LLMResult(cached, "cache", self.provider, self.model)

        if self.inner is None:
            reason = self.offline_reason or "no live client"
            return LLMResult(None, "none", "none", self.model, f"not cached; {reason}")

        result = self.inner.generate(request, schema)
        if result.output is not None:
            self.cache.put(key, self.model, request, result.output)
            return result
        if self.mode == "live":
            cached = self._from_cache(key, schema)
            if cached is not None:
                return LLMResult(cached, "cache", self.provider, self.model, result.error)
        return result
