"""M1 — конфигурация: .env (секреты) + config.yaml (настройки), immutable.

Здесь же KEYWORD_RULES — таблица keyword-скоринга из SPECIFICATION §6.3.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import yaml
from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """Фатальная ошибка конфигурации — процесс не стартует."""


# SPECIFICATION §6.3: (pattern, impact, category); несколько совпадений — максимальный impact
KEYWORD_RULES: list[tuple[re.Pattern[str], int, str]] = [
    (re.compile(r"hack|exploit|взлом|эксплойт|drained", re.IGNORECASE), 9, "hack"),
    (re.compile(r"SEC|CFTC|ЦБ РФ|запрет|ban(ned)?|регулят", re.IGNORECASE), 7, "regulation"),
    (re.compile(r"ETF|BlackRock|Fidelity|институционал", re.IGNORECASE), 7, "etf_institutional"),
    (re.compile(r"ФРС|Fed|Powell|CPI|инфляц|ставк|rate (cut|hike)|NFP|FOMC", re.IGNORECASE), 8, "macro"),
    (re.compile(r"listing|листинг|delist", re.IGNORECASE), 6, "listing"),
    (re.compile(r"liquidat|ликвидац|whale|кит(ы|ов)?\b|перев[её]л", re.IGNORECASE), 6, "whale"),
    (re.compile(r"bankrupt|банкрот|insolven|halt(ed)? withdraw", re.IGNORECASE), 9, "market"),
    (re.compile(r"partnership|партн[её]рств|integrat", re.IGNORECASE), 4, "market"),
]


@dataclass(frozen=True)
class ChannelConfig:
    id: str  # "@username" или числовой chat_id строкой
    title: str
    trust: str  # 'news' | 'opinion'
    private: bool


@dataclass(frozen=True)
class FeedConfig:
    url: str
    title: str


@dataclass(frozen=True)
class Intervals:
    rss_seconds: int = 90
    cryptopanic_seconds: int = 300
    ff_calendar_seconds: int = 600
    ff_calendar_hot_seconds: int = 120


@dataclass(frozen=True)
class ScoringConfig:
    min_impact_default: int = 6
    urgent_impact: int = 9
    max_posts_per_hour: int = 6


@dataclass(frozen=True)
class DedupConfig:
    fuzzy_threshold: int = 85
    window_hours: int = 24


@dataclass(frozen=True)
class LlmConfig:
    provider: str = "groq"
    model: str = "llama-3.3-70b-versatile"
    temperature: float = 0.2
    max_retries: int = 3
    timeout_seconds: int = 20


@dataclass(frozen=True)
class Config:
    bot_token: str
    tg_api_id: int | None
    tg_api_hash: str | None
    tg_session: str
    groq_api_key: str | None
    cryptopanic_token: str | None
    owner_chat_id: int | None
    telegram_channels: tuple[ChannelConfig, ...]
    rss_feeds: tuple[FeedConfig, ...]
    intervals: Intervals
    scoring: ScoringConfig
    dedup: DedupConfig
    llm: LlmConfig

    @property
    def telegram_enabled(self) -> bool:
        """Заполнены ли TG_API_ID/TG_API_HASH; без них бот работает только на RSS."""
        return self.tg_api_id is not None

    @classmethod
    def load(cls, env_path: str = ".env", yaml_path: str = "config.yaml") -> "Config":
        load_dotenv(env_path)

        bot_token = os.environ.get("BOT_TOKEN", "").strip()
        if not bot_token:
            raise ConfigError(
                "В .env не заполнен BOT_TOKEN. Скопируй .env.example в .env "
                "и впиши токен от @BotFather."
            )

        api_id_raw = os.environ.get("TG_API_ID", "").strip()
        api_hash = os.environ.get("TG_API_HASH", "").strip()
        if bool(api_id_raw) != bool(api_hash):
            raise ConfigError(
                "TG_API_ID и TG_API_HASH заполняются парой (my.telegram.org) — "
                "либо оба, либо оба пустые (тогда бот работает без Telegram-каналов, только RSS)."
            )
        if api_id_raw and not api_id_raw.isdigit():
            raise ConfigError("TG_API_ID должен быть числом (см. my.telegram.org).")

        owner_raw = os.environ.get("OWNER_CHAT_ID", "").strip()
        owner_chat_id: int | None = None
        if owner_raw:
            try:
                owner_chat_id = int(owner_raw)
            except ValueError:
                raise ConfigError("OWNER_CHAT_ID должен быть числом (узнать: @userinfobot).") from None

        data = cls._load_yaml(yaml_path)
        channels = tuple(cls._parse_channel(raw, yaml_path) for raw in data.get("telegram_channels", []))
        feeds = tuple(cls._parse_feed(raw, yaml_path) for raw in data.get("rss_feeds", []))

        return cls(
            bot_token=bot_token,
            tg_api_id=int(api_id_raw) if api_id_raw else None,
            tg_api_hash=api_hash or None,
            tg_session=os.environ.get("TG_SESSION", "sentinel").strip() or "sentinel",
            groq_api_key=os.environ.get("GROQ_API_KEY", "").strip() or None,
            cryptopanic_token=os.environ.get("CRYPTOPANIC_TOKEN", "").strip() or None,
            owner_chat_id=owner_chat_id,
            telegram_channels=channels,
            rss_feeds=feeds,
            intervals=Intervals(**data.get("intervals", {})),
            scoring=ScoringConfig(**data.get("scoring", {})),
            dedup=DedupConfig(**data.get("dedup", {})),
            llm=LlmConfig(**data.get("llm", {})),
        )

    @staticmethod
    def _load_yaml(yaml_path: str) -> dict:
        try:
            with open(yaml_path, encoding="utf-8") as fh:
                data = yaml.safe_load(fh)
        except FileNotFoundError:
            raise ConfigError(f"Не найден {yaml_path}.") from None
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            position = f" (строка {mark.line + 1}, позиция {mark.column + 1})" if mark else ""
            raise ConfigError(f"Повреждён {yaml_path}{position}: {exc}") from None
        if not isinstance(data, dict):
            raise ConfigError(f"Повреждён {yaml_path}: ожидался YAML-словарь.")
        return data

    @staticmethod
    def _parse_channel(raw: dict, yaml_path: str) -> ChannelConfig:
        if "id" not in raw or "title" not in raw:
            raise ConfigError(f"{yaml_path}: у telegram-канала обязательны поля id и title.")
        trust = raw.get("trust", "news")
        if trust not in ("news", "opinion"):
            raise ConfigError(f"{yaml_path}: trust канала {raw['title']!r} должен быть news или opinion.")
        return ChannelConfig(
            id=str(raw["id"]),
            title=str(raw["title"]),
            trust=trust,
            private=bool(raw.get("private", False)),
        )

    @staticmethod
    def _parse_feed(raw: dict, yaml_path: str) -> FeedConfig:
        if "url" not in raw or "title" not in raw:
            raise ConfigError(f"{yaml_path}: у RSS-фида обязательны поля url и title.")
        return FeedConfig(url=str(raw["url"]), title=str(raw["title"]))
