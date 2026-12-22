"""Environment-driven application settings.

All tunables that Phase 1's planning documents call out as configurable
resource limits live here, not scattered through the codebase.
"""
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="REPOMIND_", extra="ignore")

    # --- Application ---
    environment: str = "development"
    log_level: str = "INFO"
    log_json: bool = False
    cors_allow_origins: tuple[str, ...] = ("http://localhost:5173", "http://localhost:3000")

    # --- Database ---
    database_url: str = Field(
        default="postgresql+psycopg://repomind:repomind@localhost:5432/repomind",
        description="SQLAlchemy connection string (psycopg v3 driver).",
    )

    # --- GitHub ingestion ---
    github_api_base_url: str = "https://api.github.com"
    github_token: str | None = Field(
        default=None,
        description="Optional token to raise unauthenticated GitHub API rate limits.",
    )
    allowed_repository_hosts: tuple[str, ...] = ("github.com",)

    # --- Resource limits (initial defaults, intentionally conservative) ---
    max_repository_size_mb: int = 100
    max_analyzed_files: int = 5_000
    max_single_file_size_mb: int = 2
    clone_timeout_seconds: int = 120
    github_api_timeout_seconds: int = 10
    size_poll_interval_seconds: float = 0.5

    # --- Workspace management ---
    workspace_root: Path = Path("/tmp/repomind-workspaces")
    workspace_retention_hours: int = 24
    abandoned_job_timeout_minutes: int = 15

    # --- Worker ---
    worker_poll_interval_seconds: float = 2.0
    worker_id: str = Field(default="worker-1", description="Logical id recorded on claimed jobs.")

    git_binary: str = "git"

    # --- LLM provider (Phase 3A) ---
    llm_provider: str = Field(
        default="ollama",
        description="Which LLMProvider implementation to use: 'ollama' or 'claude'.",
    )
    llm_model: str = Field(
        default="llama3.1",
        description="Model name/identifier passed to the selected provider.",
    )
    llm_request_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_max_prompt_chars: int = 24_000
    llm_max_output_tokens: int = 2_000

    ollama_base_url: str = "http://localhost:11434"

    anthropic_api_base_url: str = "https://api.anthropic.com"
    anthropic_api_key: str | None = Field(
        default=None,
        description="Anthropic API key. Never hardcode a real value; set via env only.",
    )
    anthropic_api_version: str = "2023-06-01"


@lru_cache
def get_settings() -> Settings:
    return Settings()
