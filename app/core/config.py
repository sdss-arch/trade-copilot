"""Application configuration loaded from environment variables and optional .env file."""

from functools import lru_cache
import os
from pathlib import Path
from pydantic import BaseModel


def _load_dotenv(path: str = ".env") -> dict[str, str]:
    env_path = Path(path)
    if not env_path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, val = stripped.partition("=")
        values[key.strip()] = val.strip().strip("'\"")
    return values


class Settings(BaseModel):
    """Runtime settings for Track A B2B Foreign Trade AI Kernel."""

    app_name: str = "Foreign Trade AI Kernel (Track A)"
    sqlite_db_path: str = "./trade_copilot.db"
    database_url: str = "postgresql://copilot:copilot_dev_password@localhost:5432/trade_copilot"
    redis_url: str | None = None

    # Proxy & HTTP client
    http_proxy_url: str | None = None
    http_timeout_seconds: float = 15.0

    # Email verification
    email_verifier_provider: str = "noop"  # noop | millionverifier
    email_verifier_api_key: str | None = None

    # ESP Dispatch, Webhooks & Admin Security
    esp_provider: str = "noop"  # noop | instantly | smartlead
    esp_api_key: str | None = None
    esp_campaign_id: str | None = None
    esp_webhook_secret: str | None = None
    admin_api_key: str | None = None

    # Optional LLM / VLM
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    vlm_model: str = "gpt-4o-mini"

    @classmethod
    def from_env(cls, env_file: str = ".env") -> "Settings":
        """Build Settings from OS environment overlaid on .env defaults."""
        file_vars = _load_dotenv(env_file)
        merged = {**file_vars, **os.environ}
        kwargs: dict[str, object] = {}
        for field_name in cls.model_fields:
            env_key = field_name.upper()
            if env_key in merged and merged[env_key] != "":
                kwargs[field_name] = merged[env_key]
        return cls(**kwargs)


@lru_cache
def get_settings() -> Settings:
    """Return cached singleton settings instance."""
    return Settings.from_env()
