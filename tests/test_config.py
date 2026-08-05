"""Конфиг: BOT_TOKEN обязателен; TG_API_ID/TG_API_HASH — опциональная пара (RSS-only без них)."""
from __future__ import annotations

from pathlib import Path

import pytest

from src.config import Config, ConfigError

ENV_VARS = ("BOT_TOKEN", "TG_API_ID", "TG_API_HASH", "GROQ_API_KEY", "CRYPTOPANIC_TOKEN", "OWNER_CHAT_ID", "TG_SESSION")


def load(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **env: str) -> Config:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Config.load(env_path=str(tmp_path / "no.env"), yaml_path="config.yaml")


def test_missing_bot_token_is_fatal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        load(monkeypatch, tmp_path)


def test_empty_tg_credentials_mean_rss_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config = load(monkeypatch, tmp_path, BOT_TOKEN="123:ABC")
    assert not config.telegram_enabled
    assert config.tg_api_id is None
    assert config.tg_api_hash is None


def test_both_tg_credentials_enable_telegram(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config = load(monkeypatch, tmp_path, BOT_TOKEN="123:ABC", TG_API_ID="12345", TG_API_HASH="abcdef")
    assert config.telegram_enabled
    assert config.tg_api_id == 12345
    assert config.tg_api_hash == "abcdef"


def test_half_filled_tg_pair_is_fatal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="парой"):
        load(monkeypatch, tmp_path, BOT_TOKEN="123:ABC", TG_API_ID="12345")
    with pytest.raises(ConfigError, match="парой"):
        load(monkeypatch, tmp_path, BOT_TOKEN="123:ABC", TG_API_HASH="abcdef")


def test_non_numeric_tg_api_id_is_fatal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="TG_API_ID"):
        load(monkeypatch, tmp_path, BOT_TOKEN="123:ABC", TG_API_ID="abc", TG_API_HASH="abcdef")
