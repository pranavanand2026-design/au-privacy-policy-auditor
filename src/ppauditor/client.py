"""Thin wrapper that builds an authenticated Matilda client."""

from __future__ import annotations

import httpx
from matilda_agent_sdk import MatildaClient

from .config import Settings


class ProxyAwareMatildaClient(MatildaClient):
    """MatildaClient that honours HTTPS_PROXY and SSL_CERT_FILE.

    The SDK builds its HTTP client with trust_env=False, so it ignores proxy and
    CA-bundle settings. That breaks on corporate networks and in sandboxes that
    route traffic through a proxy; this keeps the SDK's timeouts and turns them on.
    """

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.timeout, connect=10.0),
            trust_env=True,
        )


def make_client(settings: Settings) -> MatildaClient:
    # API keys are passed as the bearer token. They cover chat and completions,
    # not file upload, so the auditor sends extracted text in the prompt.
    if settings.base_url:
        return ProxyAwareMatildaClient(token=settings.api_key, base_url=settings.base_url)
    return ProxyAwareMatildaClient(token=settings.api_key)
