from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = Field(alias="BOT_TOKEN")
    admin_ids: List[int] = Field(alias="ADMIN_IDS", min_length=1)
    target_channel_id: Optional[str] = Field(default=None, alias="TARGET_CHANNEL_ID")

    ai_base_url: str = Field(alias="AI_BASE_URL")
    ai_api_key: str = Field(default="local", alias="AI_API_KEY")
    ai_model: str = Field(alias="AI_MODEL")
    ai_model_fallbacks: str = Field(default="", alias="AI_MODEL_FALLBACKS")
    ai_timeout_seconds: int = Field(default=90, alias="AI_TIMEOUT_SECONDS")

    ai_fallback_to_local: bool = Field(default=False, alias="AI_FALLBACK_TO_LOCAL")
    local_ai_base_url: str = Field(default="http://127.0.0.1:11434/v1", alias="LOCAL_AI_BASE_URL")
    local_ai_api_key: str = Field(default="local", alias="LOCAL_AI_API_KEY")
    local_ai_model: str = Field(default="qwen2.5:7b-instruct", alias="LOCAL_AI_MODEL")
    local_ai_model_fallbacks: str = Field(default="", alias="LOCAL_AI_MODEL_FALLBACKS")
    local_ai_timeout_seconds: int = Field(default=180, alias="LOCAL_AI_TIMEOUT_SECONDS")

    db_path: str = Field(default="content_bot.sqlite3", alias="DB_PATH")
    timezone: str = Field(default="Europe/Kyiv", alias="TIMEZONE")
    scheduler_check_seconds: int = Field(default=30, alias="SCHEDULER_CHECK_SECONDS")

    @field_validator("admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> List[int]:
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [int(v) for v in value]
        if isinstance(value, str):
            return [int(part.strip()) for part in value.split(",") if part.strip()]
        raise ValueError("ADMIN_IDS must be comma-separated ids")

    @property
    def ai_model_candidates(self) -> List[str]:
        return _unique_models([self.ai_model, *self.ai_model_fallbacks.split(",")])

    @property
    def local_ai_model_candidates(self) -> List[str]:
        return _unique_models([self.local_ai_model, *self.local_ai_model_fallbacks.split(",")])

    @field_validator("target_channel_id", mode="before")
    @classmethod
    def empty_channel_to_none(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return str(value)


def _unique_models(raw_models: list[str]) -> List[str]:
    models: List[str] = []
    for raw in raw_models:
        model = str(raw).strip()
        if model and model not in models:
            models.append(model)
    return models


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
