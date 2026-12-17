from __future__ import annotations

import urllib.parse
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

    # --- Database (Neon PostgreSQL Exclusive) ---
    database_url: str = ""
    direct_database_url: str = ""
    test_database_url: str = ""
    test_direct_database_url: str = ""
    production_database_host: str = ""
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_max_overflow: int = Field(default=5, ge=0, le=20)
    db_pool_timeout_seconds: int = Field(default=15, ge=1, le=120)
    db_pool_recycle_seconds: int = Field(default=1800, ge=30, le=3600)
    db_connect_timeout_seconds: int = Field(default=10, ge=2, le=60)
    db_connect_max_retries: int = Field(default=3, ge=1, le=6)
    db_connect_retry_backoff_seconds: float = Field(default=0.75, ge=0.1, le=10.0)

    # --- Redis & Celery ---
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_task_always_eager: bool = False

    # --- Authentication & Security ---
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cors_origin_regex: str = ""  # Explicit opt-in; a shared-host wildcard would trust third-party sites
    trusted_hosts: str = ""  # Comma-separated allowed Host headers (e.g. api.example.com,localhost)
    webhook_hmac_secret: str = ""
    webhook_timestamp_tolerance_seconds: int = 300
    jwt_secret_key: str = ""
    jwt_issuer: str = "ve-lead-research-api"
    jwt_audience: str = "ve-lead-research-web"
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=120)
    refresh_token_ttl_days: int = Field(default=7, ge=1, le=90)
    access_token_default_ttl_hours: int = 720
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    bootstrap_admin_token: str = ""
    admin_username: str = ""
    admin_password_hash: str = ""
    frontend_base_url: str = "http://localhost:5173"
    email_verification_ttl_hours: int = Field(default=24, ge=1, le=168)
    password_reset_ttl_minutes: int = Field(default=30, ge=5, le=240)
    require_email_verification: bool = False

    # --- Email Delivery (SMTP) ---
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = "VE AI Lead Research"
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False

    # --- Rate Limits (requests per minute) ---
    rate_limit_login_per_min: int = 10
    rate_limit_register_per_min: int = 5
    rate_limit_recovery_per_min: int = 5
    rate_limit_research_per_min: int = 30
    rate_limit_retry_per_min: int = 15
    rate_limit_import_per_min: int = 10
    rate_limit_webhook_per_min: int = 60
    rate_limit_mcp_per_min: int = 60

    # --- Groq only; deterministic analysis when unavailable ---
    llm_provider: Literal["auto", "groq", "disabled"] = "groq"
    groq_api_key: str = ""
    groq_free_tier_enabled: bool = True
    groq_free_allowance_confirmed: bool = False
    groq_primary_model: str = "openai/gpt-oss-120b"
    groq_secondary_model: str = ""  # Legacy setting; never used for fallback
    groq_daily_limit: int = Field(default=200, ge=-1)
    groq_monthly_limit: int = Field(default=3000, ge=-1)
    groq_rpm_limit: int = Field(default=20, ge=1)
    llm_max_input_chars: int = Field(default=24000, ge=1000, le=100000)
    llm_max_output_tokens: int = Field(default=2048, ge=128, le=8192)
    llm_timeout_seconds: int = 30
    llm_max_retries: int = Field(default=1, ge=0, le=3)

    # --- Strict Free-Only Provider Policy & Quotas ---
    # Monthly / daily limit semantics:
    #   0  = DISABLED (no external requests permitted)
    #   >0 = Strict quota cap
    #   -1 = Unlimited (only for free local/public providers)
    free_only_mode: bool = True
    allow_paid_providers: bool = False
    max_paid_api_cost_usd: float = Field(default=0.0, ge=0.0)

    tavily_api_key: str = ""
    tavily_paygo_disabled_confirmed: bool = False
    tavily_monthly_limit: int = 0
    tavily_daily_limit: int = Field(default=200, ge=-1)
    enable_duckduckgo_fallback: bool = False
    serper_api_key: str = ""

    firecrawl_api_key: str = ""
    firecrawl_monthly_limit: int = 0
    firecrawl_daily_limit: int = Field(default=50, ge=-1)

    enable_crawl4ai: bool = False
    enable_playwright: bool = False
    enable_google_public_dns: bool = False
    enable_historical_checks: bool = False
    crawler_max_response_bytes: int = Field(default=2_000_000, ge=65536, le=10_000_000)
    crawler_max_redirects: int = Field(default=4, ge=0, le=8)
    crawler_max_concurrency: int = Field(default=4, ge=1, le=8)
    rdap_bootstrap_url: str = "https://data.iana.org/rdap/dns.json"

    companies_house_api_key: str = ""
    sec_edgar_user_agent: str = ""
    abr_guid: str = ""
    data_gov_in_api_key: str = ""
    enable_ca_orgbook: bool = True
    enable_gdelt_news: bool = True
    enable_google_news: bool = True
    enable_public_job_boards: bool = True
    news_stale_days: int = 365

    # --- Research Budgets, Rate Limits, Circuit Breakers & Cache ---
    provider_timeout_seconds: int = 15
    provider_max_retries: int = Field(default=2, ge=0, le=4)
    provider_circuit_breaker_failures: int = Field(default=3, ge=1, le=20)
    provider_circuit_breaker_cooldown_seconds: int = Field(default=60, ge=5, le=600)
    provider_default_rpm_limit: int = Field(default=30, ge=1, le=300)
    research_job_budget_seconds: int = 480
    max_search_calls_per_job: int = 20
    max_pages_per_job: int = 16
    max_llm_calls_per_job: int = Field(default=12, ge=1, le=50)
    max_provider_calls_per_job: int = Field(default=40, ge=1, le=200)
    entity_max_website_validations: int = Field(default=3, ge=1, le=6)
    max_curated_sources_per_category: int = 6
    cache_ttl_search_seconds: int = 86400
    cache_ttl_crawl_seconds: int = 86400
    cache_ttl_rdap_seconds: int = 604800
    cache_ttl_registry_seconds: int = 604800
    cache_ttl_archive_seconds: int = 604800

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

    @field_validator("llm_provider", mode="before")
    @classmethod
    def retired_provider_means_disabled(cls, v: object) -> object:
        """A server still set to the removed Ollama must start. AI stays off: another provider is never chosen for the owner."""
        return "disabled" if isinstance(v, str) and v.strip().lower() == "ollama" else v

    @field_validator("tavily_monthly_limit", "firecrawl_monthly_limit", "tavily_daily_limit", "firecrawl_daily_limit", "groq_daily_limit", "groq_monthly_limit")
    @classmethod
    def validate_monthly_limit(cls, v: int) -> int:
        if v < -1:
            raise ValueError("Provider limit must be -1 (unlimited), 0 (disabled), or > 0.")
        return v

    @model_validator(mode="after")
    def sync_managed_redis_urls(self) -> "Settings":
        """
        Sync managed Redis URLs across REDIS_URL, CELERY_BROKER_URL, and CELERY_RESULT_BACKEND,
        and prevent production from silently falling back to localhost Redis defaults.
        """
        default_redis = "redis://localhost:6379/0"
        default_broker = "redis://localhost:6379/1"
        default_backend = "redis://localhost:6379/2"

        if self.app_env == "production" and not self.celery_task_always_eager:
            if self.redis_url == default_redis:
                self.redis_url = ""
            if self.celery_broker_url == default_broker:
                self.celery_broker_url = ""
            if self.celery_result_backend == default_backend:
                self.celery_result_backend = ""

        managed_primary = ""
        for candidate in (self.redis_url, self.celery_broker_url, self.celery_result_backend):
            c = (candidate or "").strip()
            if c and c not in (default_redis, default_broker, default_backend):
                managed_primary = c
                break

        if managed_primary:
            if not (self.redis_url or "").strip() or self.redis_url == default_redis:
                self.redis_url = managed_primary
            if not (self.celery_broker_url or "").strip() or self.celery_broker_url == default_broker:
                self.celery_broker_url = managed_primary
            if not (self.celery_result_backend or "").strip() or self.celery_result_backend == default_backend:
                self.celery_result_backend = managed_primary
        return self

    @staticmethod
    def _validate_neon_postgres_url(url: str, field_name: str) -> None:
        raw = (url or "").strip()
        if not raw:
            return
        lowered = raw.lower()
        if lowered.startswith("sqlite"):
            raise ValueError(f"{field_name}: SQLite is prohibited; Neon PostgreSQL is required.")
        if not lowered.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
            raise ValueError(f"{field_name}: must be a PostgreSQL connection URL (postgresql+psycopg://...).")
        host = (urllib.parse.urlparse(raw).hostname or "").lower()
        if host in ("", "localhost", "127.0.0.1", "::1", "postgres", "db", "0.0.0.0"):
            raise ValueError(f"{field_name}: local PostgreSQL hosts are prohibited; use Neon PostgreSQL.")

    @model_validator(mode="after")
    def enforce_production_and_db_safety(self) -> "Settings":
        """Enforce Neon PostgreSQL exclusive persistence and strip insecure defaults in production."""
        db_url = (self.database_url or "").strip()
        direct_url = (self.direct_database_url or "").strip()
        test_url = (self.test_database_url or "").strip()
        test_direct_url = (self.test_direct_database_url or "").strip()

        self._validate_neon_postgres_url(db_url, "DATABASE_URL")
        self._validate_neon_postgres_url(direct_url, "DIRECT_DATABASE_URL")
        self._validate_neon_postgres_url(test_url, "TEST_DATABASE_URL")
        self._validate_neon_postgres_url(test_direct_url, "TEST_DIRECT_DATABASE_URL")

        if self.app_env != "test":
            if not db_url:
                raise ValueError("DATABASE_URL (pooled Neon PostgreSQL) is required outside test mode.")
            if not direct_url:
                raise ValueError("DIRECT_DATABASE_URL (direct Neon PostgreSQL) is required outside test mode.")

        prod_host = (self.production_database_host or "").strip().lower()
        if prod_host and self.app_env in ("development", "test"):
            for label, candidate in (
                ("DATABASE_URL", db_url),
                ("DIRECT_DATABASE_URL", direct_url),
                ("TEST_DATABASE_URL", test_url),
                ("TEST_DIRECT_DATABASE_URL", test_direct_url),
            ):
                if not candidate:
                    continue
                host = (urllib.parse.urlparse(candidate).hostname or "").lower()
                if host == prod_host or prod_host in host:
                    raise ValueError(
                        f"{label}: refusing to use production database host '{host}' when APP_ENV={self.app_env}. "
                        "Use a separate Neon dev/test branch."
                    )

        if self.free_only_mode:
            if self.allow_paid_providers:
                raise ValueError("ALLOW_PAID_PROVIDERS cannot be enabled while FREE_ONLY_MODE=true.")
            if self.max_paid_api_cost_usd > 0:
                raise ValueError("MAX_PAID_API_COST_USD must be 0 when FREE_ONLY_MODE=true.")

        admin_user = self.admin_username.strip()
        admin_hash = self.admin_password_hash.strip()
        if bool(admin_user) != bool(admin_hash):
            raise ValueError("ADMIN_USERNAME and ADMIN_PASSWORD_HASH must both be set together.")
        if admin_hash and not admin_hash.startswith("$argon2id$"):
            raise ValueError("ADMIN_PASSWORD_HASH must be a valid Argon2id hash ($argon2id$...).")

        if self.app_env == "production":
            self.debug = False
            insecure_hmac_defaults = {
                "dev-webhook-hmac-secret-change-in-prod",
                "change-me-to-a-strong-random-hmac-secret",
            }
            if self.webhook_hmac_secret.strip() in insecure_hmac_defaults:
                self.webhook_hmac_secret = ""
            insecure_jwt_defaults = {
                "dev-jwt-secret-change-in-prod",
                "change-me-to-a-strong-random-jwt-secret",
                "change-me",
                "secret",
            }
            if self.jwt_secret_key.strip().lower() in insecure_jwt_defaults:
                self.jwt_secret_key = ""
            if "cors_allowed_origins" not in self.model_fields_set:
                self.cors_allowed_origins = ""
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def trusted_hosts_list(self) -> list[str]:
        return [h.strip() for h in self.trusted_hosts.split(",") if h.strip()]

    @property
    def email_delivery_configured(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_from_email.strip())

    @property
    def email_verification_enforced(self) -> bool:
        return bool(self.require_email_verification or self.email_delivery_configured)

    @staticmethod
    def is_neon_pooled_url(url: str) -> bool:
        host = (urllib.parse.urlparse((url or "").strip()).hostname or "").lower()
        return "-pooler" in host

    @property
    def uses_local_redis(self) -> bool:
        for url in (self.redis_url, self.celery_broker_url, self.celery_result_backend):
            host = (urllib.parse.urlparse(url or "").hostname or "").lower()
            if host in ("localhost", "127.0.0.1", "::1"):
                return True
        return False

    @staticmethod
    def mask_url(url: str) -> dict[str, object]:
        if not url or not url.strip():
            return {"configured": False, "scheme": None, "host": None, "port": None, "tls": False}
        parsed = urllib.parse.urlparse(url.strip())
        return {
            "configured": True,
            "scheme": parsed.scheme,
            "host": parsed.hostname,
            "port": parsed.port,
            "tls": parsed.scheme == "rediss",
        }

    def sensitive_values(self) -> list[str]:
        """Return configured non-empty secret strings for log redaction."""
        candidates = [
            self.webhook_hmac_secret,
            self.jwt_secret_key,
            self.bootstrap_admin_token,
            self.smtp_password,
            self.admin_password_hash,
            self.groq_api_key,
            self.tavily_api_key,
            self.firecrawl_api_key,
            self.companies_house_api_key,
            self.crm_webhook_secret,
        ]
        for url in (
            self.database_url,
            self.direct_database_url,
            self.test_database_url,
            self.test_direct_database_url,
            self.redis_url,
            self.celery_broker_url,
            self.celery_result_backend,
        ):
            try:
                parsed = urllib.parse.urlparse(url or "")
                if parsed.password:
                    candidates.append(parsed.password)
            except ValueError:
                pass
        return [s for s in candidates if s and len(s) >= 6]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
