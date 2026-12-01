from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_path: str = "var/automation.db"

    # "fake" runs fully offline with rule-based extraction. "openai" uses structured outputs.
    llm_provider: str = "fake"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"

    # Inbound webhooks must be signed with this secret (see app/security.py).
    webhook_secret: str = "dev-secret-change-me"
    signature_tolerance_seconds: int = 300

    # Admin endpoints (runs, retry, test events). Empty means no check, for local dev only.
    admin_token: str = ""

    # Outbound. With dry_run on, nothing leaves the machine: messages land in the outbox table.
    dry_run: bool = True
    slack_webhook_url: str | None = None
    crm_webhook_url: str | None = None
    http_timeout_seconds: float = 10.0

    # Retry policy for transient failures.
    max_attempts: int = 5
    backoff_base_seconds: float = 2.0
    backoff_max_seconds: float = 300.0

    # A run stuck in "running" longer than this is assumed to belong to a dead worker.
    run_lease_seconds: float = 120.0

    run_worker_inline: bool = True
    worker_poll_seconds: float = 0.5

    cors_origins: list[str] = ["http://localhost:3000"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
