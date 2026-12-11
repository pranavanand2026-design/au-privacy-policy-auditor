"""Thin wrapper that builds an authenticated Matilda client."""

from __future__ import annotations

from matilda_agent_sdk import MatildaClient

from .config import Settings


def make_client(settings: Settings) -> MatildaClient:
    # API keys are passed as the bearer token. They cover chat and completions,
    # not file upload, so the auditor sends extracted text in the prompt.
    if settings.base_url:
        return MatildaClient(token=settings.api_key, base_url=settings.base_url)
    return MatildaClient(token=settings.api_key)
