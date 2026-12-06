from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "OrderGuard"
    app_env: str = "local"
    database_url: str
    redis_url: str
    llm_model: str
    llm_api_key: str | None = None

    shipment_timeout_hours: int = 48
    logistics_stalled_hours: int = 48
    logistics_recheck_hours: int = 12
    max_monitor_count: int = 3
    memory_backend: str = "postgres"
    demo_clock: bool = True
    mcp_timeout_seconds: float = 20
    history_turns: int = 6
    summary_max_chars: int = 1200
    model_input_token_budget: int = 24000
    llm_timeout_seconds: float = 45
    investigation_timeout_seconds: float = 120
    confirmation_secret: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
