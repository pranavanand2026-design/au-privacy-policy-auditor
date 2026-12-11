import pytest

from ppauditor.config import ConfigError, load_settings


def test_missing_key_raises(monkeypatch):
    monkeypatch.setattr("ppauditor.config.load_dotenv", lambda: None)
    monkeypatch.delenv("MATILDA_API_KEY", raising=False)
    with pytest.raises(ConfigError):
        load_settings()


def test_malformed_key_raises(monkeypatch):
    monkeypatch.setattr("ppauditor.config.load_dotenv", lambda: None)
    monkeypatch.setenv("MATILDA_API_KEY", "sk-not-matilda")
    with pytest.raises(ConfigError):
        load_settings()


def test_valid_key_loads(monkeypatch):
    monkeypatch.setattr("ppauditor.config.load_dotenv", lambda: None)
    monkeypatch.setenv("MATILDA_API_KEY", "mc_live_test123")
    monkeypatch.delenv("MATILDA_API_BASE_URL", raising=False)
    settings = load_settings()
    assert settings.api_key == "mc_live_test123"
    assert settings.base_url is None


def test_service_account_key_loads(monkeypatch):
    monkeypatch.setattr("ppauditor.config.load_dotenv", lambda: None)
    monkeypatch.setenv("MATILDA_API_KEY", "mc_sa_test123")
    assert load_settings().api_key == "mc_sa_test123"
