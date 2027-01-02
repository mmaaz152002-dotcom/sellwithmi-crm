from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "Agency CRM"
    environment: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    database_url: str = "sqlite:///./agency_crm.db"
    secret_key: str = "dev-only-change-me-in-production-please-32chars"
    frontend_url: str = "http://localhost:5173"
    cors_origins: str = "http://localhost:5173"
    cookie_secure: bool = False
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    # Concurrent tabs can present the same refresh token while a rotation is
    # in flight; replays of a just-rotated token inside this window are
    # treated as that race, not theft (see routers/auth.py refresh).
    refresh_reuse_grace_seconds: int = 60
    smtp_host: str = ""
    smtp_port: int = 1025
    smtp_from: str = "crm@localhost"
    seed_owner_email: str = "owner@example.com"
    seed_owner_password: str = "ChangeMe123!"
    seed_owner_name: str = "Agency Owner"
    email_credential_encryption_key: str = ""  # Fernet key; dev fallback derives from secret_key
    email_webhook_secret: str = ""
    public_base_url: str = "http://localhost:8000"
    automation_allow_private_webhooks: bool = False  # dev only; SSRF guard otherwise
    email_allow_private_hosts: bool = False  # dev only (Mailpit/localhost SMTP+IMAP)
    ses_sns_topic_arns: str = ""  # comma list; if set, SES webhook topic must match
    upload_data_dir: str = "data/uploads"  # task attachments (local; S3/MinIO later)
    upload_max_bytes: int = 10 * 1024 * 1024
    # Phase 11 AI (OpenRouter, backend only; never expose key to frontend/logs)
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    ai_model_classify: str = "openai/gpt-4o-mini"
    ai_model_reply: str = "openai/gpt-4o-mini"
    ai_model_summary: str = "openai/gpt-4o-mini"
    ai_model_personalize: str = "openai/gpt-4o-mini"
    ai_model_copilot: str = "openai/gpt-4o-mini"
    ai_model_briefing: str = "openai/gpt-4o-mini"
    ai_model_lost_reasons: str = "openai/gpt-4o-mini"
    ai_model_automation: str = "openai/gpt-4o-mini"
    ai_model_campaign_copy: str = "openai/gpt-4o-mini"
    ai_timeout_seconds: float = 30.0
    ai_max_retries: int = 2
    ai_rate_limit_per_minute: int = 30
    # Phase 13 web push (VAPID). Generate once, keep private key backend-only.
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:owner@example.com"
    @property
    def cors_list(self): return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

@lru_cache
def get_settings(): return Settings()


WEAK_SECRETS = ("change-me", "dev-only", "password", "secret123", "example")
def validate_settings(st: Settings) -> list[str]:
    """Return production problems; caller fails fast in production, warns otherwise."""
    problems = []
    if len(st.secret_key) < 32 or any(w in st.secret_key.lower() for w in WEAK_SECRETS):
        problems.append("SECRET_KEY is weak/default: generate a long random value (see .env.example)")
    if st.debug:
        problems.append("DEBUG must be false in production")
    if "*" in st.cors_list:
        problems.append("CORS_ORIGINS must not contain * with credentialed cookies")
    if st.environment == "production":
        if not st.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production (HTTPS)")
        if st.seed_owner_password in ("ChangeMe123!", "password", "") or "change" in st.seed_owner_password.lower():
            problems.append("SEED_OWNER_PASSWORD is default/weak: set a strong unique password")
        if st.cors_origins.startswith("http://localhost") and "https://" not in st.cors_origins:
            problems.append("CORS_ORIGINS/FRONTEND_URL still localhost in production")
        if not st.email_credential_encryption_key:
            problems.append("EMAIL_CREDENTIAL_ENCRYPTION_KEY is required in production "
                            "(encrypts email connection/SMTP/IMAP/SES secrets)")
        if st.email_allow_private_hosts:
            problems.append("EMAIL_ALLOW_PRIVATE_HOSTS must be false in production")
    return problems
