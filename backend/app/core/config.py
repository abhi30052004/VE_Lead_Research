from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---
    app_name: str = "VE AI Lead Research"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    # --- Database ---
    database_url: str = "sqlite:///./ve_lead_research.db"

    # --- Redis & Celery ---
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_task_always_eager: bool = False

    # --- Authentication & Security ---
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cors_origin_regex: str = ""
    webhook_hmac_secret: str = "dev-webhook-hmac-secret-change-in-prod"
    webhook_timestamp_tolerance_seconds: int = 300
    access_token_default_ttl_hours: int = 720
    bootstrap_admin_token: str = ""
    demo_mode: bool = True
    demo_admin_username: str = "admin"
    demo_admin_password_hash: str = (
        "$argon2id$v=19$m=65536,t=3,p=4$b5AHvJOc322o0J5tedYswA$Wjquk8PMvpevQa5UkLGmQcM6qFouBmARJlRyzUH8BmQ"
    )

    # --- Rate Limits (requests per minute) ---
    rate_limit_login_per_min: int = 10
    rate_limit_research_per_min: int = 30
    rate_limit_retry_per_min: int = 15
    rate_limit_import_per_min: int = 10
    rate_limit_webhook_per_min: int = 60
    rate_limit_mcp_per_min: int = 60

    # --- LLM Manager ---
    llm_provider: Literal["groq", "ollama", "disabled"] = "groq"
    groq_api_key: str = ""
    groq_primary_model: str = "openai/gpt-oss-120b"
    groq_secondary_model: str = "openai/gpt-oss-20b"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    llm_timeout_seconds: int = 30
    llm_max_retries: int = 1

    # --- Free-First Providers & Quotas ---
    # Monthly limit semantics:
    #   0  = DISABLED (no external requests permitted)
    #   >0 = Strict monthly request quota
    #   -1 = Unlimited
    tavily_api_key: str = ""
    tavily_monthly_limit: int = 0
    searxng_base_url: str = ""

    firecrawl_api_key: str = ""
    firecrawl_monthly_limit: int = 0

    companies_house_api_key: str = ""
    sec_edgar_user_agent: str = "VirtualEmployeeLeadResearch research@example.com"

    # --- Research Budgets & Cache ---
    provider_timeout_seconds: int = 15
    research_job_budget_seconds: int = 480
    max_search_calls_per_job: int = 8
    max_pages_per_job: int = 12
    max_crawl_depth: int = 2
    max_curated_sources_per_category: int = 6
    cache_ttl_search_seconds: int = 86400
    cache_ttl_crawl_seconds: int = 86400
    cache_ttl_rdap_seconds: int = 604800
    cache_ttl_registry_seconds: int = 604800

    # --- Scoring & Triage Thresholds ---
    domain_new_age_days: int = 180
    triage_high_risk_threshold: int = 65
    triage_medium_risk_threshold: int = 35
    triage_min_coverage_threshold: int = 50
    triage_min_identity_review_threshold: int = 60
    triage_low_identity_min_threshold: int = 70
    triage_official_warning_identity_threshold: int = 80

    # --- Data Retention & Compliance ---
    raw_fetch_retention_days: int = 30
    research_history_retention_days: int = 365

    # --- Outbound CRM Integration ---
    crm_webhook_url: str = ""
    crm_webhook_secret: str = ""
    crm_auto_push_low_risk: bool = False

    @field_validator("tavily_monthly_limit", "firecrawl_monthly_limit")
    @classmethod
    def validate_monthly_limit(cls, v: int) -> int:
        if v < -1:
            raise ValueError("Monthly limit must be -1 (unlimited), 0 (disabled), or > 0.")
        return v

    @model_validator(mode="after")
    def sync_managed_redis_urls(self) -> "Settings":
        """If a managed REDIS_URL is provided without explicit Celery URLs, reuse REDIS_URL."""
        default_broker = "redis://localhost:6379/1"
        default_backend = "redis://localhost:6379/2"
        default_redis = "redis://localhost:6379/0"
        if self.redis_url and self.redis_url != default_redis:
            if self.celery_broker_url == default_broker:
                self.celery_broker_url = self.redis_url
            if self.celery_result_backend == default_backend:
                self.celery_result_backend = self.redis_url
        return self

    @property
    def demo_login_enabled(self) -> bool:
        return self.demo_mode and bool(self.demo_admin_password_hash.strip())

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def sensitive_values(self) -> list[str]:
        """Return configured non-empty secret strings for log redaction."""
        candidates = [
            self.webhook_hmac_secret,
            self.bootstrap_admin_token,
            self.demo_admin_password_hash,
            self.groq_api_key,
            self.tavily_api_key,
            self.firecrawl_api_key,
            self.companies_house_api_key,
            self.crm_webhook_secret,
        ]
        return [s for s in candidates if s and len(s) >= 6]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
