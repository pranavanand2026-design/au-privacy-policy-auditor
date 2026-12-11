"""Settings loaded from the environment (or a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# mc_live_: personal API key. mc_sa_: service-account key.
KEY_PREFIXES = ("mc_live_", "mc_sa_")


class ConfigError(RuntimeError):
    """Raised when a required setting is missing or malformed."""


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str | None = None


def load_settings() -> Settings:
    load_dotenv()
    api_key = os.environ.get("MATILDA_API_KEY", "").strip()
    if not api_key:
        raise ConfigError("MATILDA_API_KEY is not set. Copy .env.example to .env and add your key.")
    if not api_key.startswith(KEY_PREFIXES):
        raise ConfigError("MATILDA_API_KEY should start with 'mc_live_' or 'mc_sa_'.")
    base_url = os.environ.get("MATILDA_API_BASE_URL", "").strip() or None
    return Settings(api_key=api_key, base_url=base_url)
