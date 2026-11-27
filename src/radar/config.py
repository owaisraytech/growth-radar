"""Application settings, read from environment variables and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

LLMProvider = Literal["openai", "anthropic", "foundry", "none"]

# Used when RADAR_LLM_MODEL is empty. Change the model with the env var, not here.
DEFAULT_MODELS: dict[str, str] = {
    "openai": "gpt-5.5",
    "anthropic": "claude-opus-5-5",
    "foundry": "claude-opus-5-5",
    "none": "none",
}
# auto: cached answer first, then call the provider and cache the result.
# offline: cached answers only, never touch the network (demo with Wi-Fi off).
# live: always call the provider (used by `refresh` to re-word everything).
LLMMode = Literal["auto", "offline", "live"]
Effort = Literal["low", "medium", "high"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RADAR_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `RADAR_LLM_MODEL=` in .env means "use the default"
        extra="ignore",
    )

    root_dir: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    config_dir: Path = PROJECT_ROOT / "config"

    llm_provider: LLMProvider = "openai"
    llm_model: str | None = None
    llm_mode: LLMMode = "auto"
    llm_effort: Effort = "medium"
    llm_timeout_s: float = 60.0
    # Base URL the brief links back to (the app as people open it).
    app_url: str = "http://localhost:8501"

    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENAI_API_KEY", "RADAR_OPENAI_API_KEY")
    )
    openai_base_url: str | None = None  # e.g. an Azure OpenAI endpoint

    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "RADAR_ANTHROPIC_API_KEY")
    )
    foundry_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_FOUNDRY_API_KEY", "RADAR_FOUNDRY_API_KEY"),
    )
    foundry_resource: str | None = None

    @property
    def resolved_model(self) -> str:
        """The model to call: RADAR_LLM_MODEL, or the provider's default."""
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]

    @property
    def raw_dir(self) -> Path:
        """Default folder for the input CSVs."""
        return self.data_dir / "raw"

    @property
    def db_dir(self) -> Path:
        """Versioned DuckDB files plus the CURRENT pointer."""
        return self.data_dir / "db"

    @property
    def state_db(self) -> Path:
        """SQLite file for state that must survive a data refresh (LLM cache, feedback)."""
        return self.data_dir / "state" / "app_state.sqlite"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
