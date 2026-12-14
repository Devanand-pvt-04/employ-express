from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Instance-level settings, read from environment variables (or a .env file).

    Nothing user-specific lives here: roles, stacks, locations and the like are
    per-user preferences stored in the database.
    """

    model_config = SettingsConfigDict(env_prefix="EE_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/employexpress.db"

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

    # Nightly backup: local hour to run, snapshots to keep on disk, and optional
    # S3-compatible storage (e.g. Oracle Object Storage) to copy them to.
    backup_hour: int = 3
    backup_keep: int = 7
    backup_s3_endpoint: str = ""
    backup_s3_region: str = ""
    backup_s3_bucket: str = ""
    backup_s3_access_key: str = ""
    backup_s3_secret_key: str = ""

    # Network timeout for connection tests, in seconds.
    connection_timeout: float = 10.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
