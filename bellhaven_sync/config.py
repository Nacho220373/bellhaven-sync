"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_WEBSITE_URL = "https://analyst-assessment-production.up.railway.app"
DEFAULT_API_BASE_URL = "https://analyst-assessment-production.up.railway.app/api/v1"


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Bellhaven scraping and CRM access."""

    website_url: str
    api_base_url: str
    api_token: str
    data_dir: Path = Path("data")
    request_timeout: float = 30.0


def load_settings(env_file: Path | None = None, require_token: bool = True) -> Settings:
    """Load configuration from `.env` (if present) and process environment."""
    load_dotenv(dotenv_path=env_file)

    website_url = os.getenv("BELLHAVEN_WEBSITE_URL", DEFAULT_WEBSITE_URL).strip().rstrip("/")
    api_base_url = os.getenv("BELLHAVEN_API_BASE_URL", DEFAULT_API_BASE_URL).strip().rstrip("/")
    api_token = os.getenv("BELLHAVEN_API_TOKEN", "").strip()
    data_dir = Path(os.getenv("BELLHAVEN_DATA_DIR", "data").strip() or "data")

    if require_token and not api_token:
        raise ValueError(
            "BELLHAVEN_API_TOKEN is required. Set it in your .env file or environment."
        )

    return Settings(
        website_url=website_url,
        api_base_url=api_base_url,
        api_token=api_token,
        data_dir=data_dir,
    )
