from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Instance-level settings, read from environment variables (or a .env file).

    Nothing user-specific lives here: roles, stacks, locations and the like are
    per-user preferences stored in the database.
    """

    model_config = SettingsConfigDict(env_prefix="EE_", env_file=".env", extra="ignore")

    # A local SQLite file for development, or the libsql://... URL of a Turso database in the
    # cloud (with its token in database_auth_token).
    database_url: str = "sqlite:///./data/employexpress.db"
    database_auth_token: str = ""

    # Signs session cookies. Must be set to a long random value outside dev.
    session_secret: str = "dev-only-change-me"
    session_max_age_days: int = 30
    # Set true when the UI is served over HTTPS.
    secure_cookies: bool = False

    # Fernet key used to encrypt stored secrets (app passwords, bot tokens).
    # Generate one with: python scripts/gen_keys.py
    encryption_key: str = ""

    max_users: int = 4
    allow_signup: bool = True

    # Hosted LLM, any OpenAI-compatible API. Defaults to Groq's free tier.
    # Each user can override all three on the Setup screen. A key set here is
    # shared by users who haven't entered their own.
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-20b"
    llm_api_key: str = ""

    # Timezone for scheduled jobs (backups now, digests later).
    timezone: str = "Asia/Kolkata"

    # Shared secret that Cloud Scheduler sends to POST /api/jobs/<name>. Scheduled jobs are
    # refused while it is empty.
    cron_secret: str = ""

    # Nightly backup: S3-compatible storage (e.g. Cloudflare R2's free 10 GB) to upload to.
    # Without it, the backup job is skipped.
    backup_s3_endpoint: str = ""
    backup_s3_region: str = ""
    backup_s3_bucket: str = ""
    backup_s3_access_key: str = ""
    backup_s3_secret_key: str = ""

    # How long one discovery run (the hourly `tick` job) may work, in seconds. Keep it under the
    # Cloud Run request timeout (900 s) and the Cloud Scheduler attempt deadline.
    discovery_budget_seconds: float = 600.0

    # Matching (the second part of `tick`): how long it may work, in seconds, and how many job
    # descriptions the AI model reads per run for each API key. Groq's free plan allows about
    # 200K tokens a day per model; one reading takes about 2.5K, and resume and alert reading
    # need some too, so 3 an hour (72 a day) leaves room. Jobs not read yet are scored on
    # keywords.
    match_budget_seconds: float = 150.0
    match_ai_per_run: int = 3

    # The web UI's address (the Pages site), linked from digests. Optional.
    app_url: str = ""

    # Network timeout for connection tests, in seconds.
    connection_timeout: float = 10.0
    # Timeout for AI model calls such as reading a resume, in seconds.
    llm_timeout: float = 90.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
