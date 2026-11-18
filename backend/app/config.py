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

    # Default Ollama endpoint; each user can override it on the Setup screen.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"

    # Network timeout for connection tests, in seconds.
    connection_timeout: float = 10.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
