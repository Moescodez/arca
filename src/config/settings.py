"""
SOXL Ultimate Prediction Engine — Centralised Configuration

Loads environment variables from the project-root ``.env`` file,
provides typed access to all configuration values, and exposes a
``validate_config()`` helper that can be called at application startup.

Import-safe design
------------------
Importing this module **never** raises an exception, even when keys are
missing.  Call ``validate_config()`` explicitly (e.g. inside ``main.py``)
when you want to enforce that required secrets are present.

Test mode
---------
Set ``TEST_MODE=1`` in the environment (or in your pytest fixtures) to
bypass strict validation so the project can run without real API keys.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

# ---------------------------------------------------------------------------
# Load .env before anything else
# ---------------------------------------------------------------------------
# Resolve repo root:  src/config/settings.py  →  repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DOTENV_PATH = _REPO_ROOT / ".env"

# python-dotenv is an optional dependency in test environments; guard import.
try:
    from dotenv import load_dotenv

    load_dotenv(dotenv_path=_DOTENV_PATH, override=False)
except Exception:  # pragma: no cover
    # If python-dotenv is missing we fall back to os.environ only.
    pass

# ---------------------------------------------------------------------------
# Test-mode flag
# ---------------------------------------------------------------------------
TEST_MODE: bool = os.getenv("TEST_MODE", "").lower() in ("1", "true", "yes", "on")

# ML during daily scans is opt-in research only (Phase 5). Default: off.
ENABLE_ML_SCAN: bool = os.getenv("ENABLE_ML_SCAN", "").lower() in ("1", "true", "yes", "on")

# ---------------------------------------------------------------------------
# Required keys for production
# ---------------------------------------------------------------------------
# In production at least one data provider should be configured.  We list
# the *primary* keys here; ``validate_config()`` will complain if ALL of
# them are missing.  Optional keys (Discord, Telegram, SMTP, etc.) are
# omitted from this list because the project degrades gracefully without
# them.
REQUIRED_KEYS: List[str] = [
    "MASSIVE_API_KEY",
    "POLYGON_API_KEY",
    "ALPHA_VANTAGE_API_KEY",
]

# Optional keys used throughout the project but not required for core runs.
OPTIONAL_KEYS: List[str] = [
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "NEWS_API_KEY",
    "DISCORD_WEBHOOK_URL",
    "TELEGRAM_BOT_TOKEN",
    "FINNHUB_API_KEY",
    "NOTION_API_KEY",
    "NOTION_RESEARCH_DATABASE_ID",
    "TV_USERNAME",
    "TV_PASSWORD",
    "SMTP_USERNAME",
    "SMTP_PASSWORD",
]


# ---------------------------------------------------------------------------
# Settings dataclass
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Settings:
    """Typed container for every environment variable the project uses."""

    # --- Primary data ---
    massive_api_key: str = field(default_factory=lambda: os.getenv("MASSIVE_API_KEY", ""))
    """Massive (massive.com) — primary real-time & historical stock data."""

    polygon_api_key: str = field(default_factory=lambda: os.getenv("POLYGON_API_KEY", ""))
    """Polygon.io — backup real-time quotes & intraday bars."""

    alpha_vantage_api_key: str = field(default_factory=lambda: os.getenv("ALPHA_VANTAGE_API_KEY", ""))
    """Alpha Vantage — fundamental data (earnings, balance sheets, etc.)."""

    # --- Sentiment & news ---
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    """OpenAI — sentiment analysis / news processing."""

    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    """Google Gemini — standalone FORGE orchestration (optional)."""

    google_api_key: str = field(default_factory=lambda: os.getenv("GOOGLE_API_KEY", ""))
    """Google API key alias; takes precedence for the Google Gen AI SDK."""

    news_api_key: str = field(default_factory=lambda: os.getenv("NEWS_API_KEY", ""))
    """NewsAPI — news headlines for sentiment scoring."""

    # --- Alerts ---
    discord_webhook_url: str = field(default_factory=lambda: os.getenv("DISCORD_WEBHOOK_URL", ""))
    """Discord webhook URL — trade alert notifications."""

    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    """Telegram bot token — alternative trade alerts."""

    # --- Optional / legacy ---
    finnhub_api_key: str = field(default_factory=lambda: os.getenv("FINNHUB_API_KEY", ""))
    """Finnhub — earnings calendar, EPS surprises, company profiles."""

    notion_api_key: str = field(default_factory=lambda: os.getenv("NOTION_API_KEY", ""))
    """Notion — research database integration (optional)."""

    notion_research_database_id: str = field(
        default_factory=lambda: os.getenv("NOTION_RESEARCH_DATABASE_ID", "")
    )
    """Notion database ID for Research Board sync (Phase NS1)."""

    tv_username: str = field(default_factory=lambda: os.getenv("TV_USERNAME", ""))
    """TradingView username (optional — currently disabled)."""

    tv_password: str = field(default_factory=lambda: os.getenv("TV_PASSWORD", ""))
    """TradingView password (optional — currently disabled)."""

    smtp_username: str = field(default_factory=lambda: os.getenv("SMTP_USERNAME", ""))
    """SMTP username — optional email delivery for Excel reports."""

    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    """SMTP password — optional email delivery for Excel reports."""

    enable_ml_scan: bool = field(
        default_factory=lambda: os.getenv("ENABLE_ML_SCAN", "").lower() in ("1", "true", "yes", "on")
    )
    """When True, daily scans may attach optional ML research (predict-only, no retrain)."""
    @property
    def has_data_provider(self) -> bool:
        """True when at least one stock-data API key is populated."""
        return any(
            [
                self.massive_api_key,
                self.polygon_api_key,
                self.alpha_vantage_api_key,
            ]
        )

    @property
    def has_discord(self) -> bool:
        """True when Discord webhook is configured."""
        return bool(self.discord_webhook_url)

    @property
    def has_telegram(self) -> bool:
        """True when Telegram bot token is configured."""
        return bool(self.telegram_bot_token)

    @property
    def has_finnhub(self) -> bool:
        """True when Finnhub key is configured."""
        return bool(self.finnhub_api_key)

    @property
    def has_newsapi(self) -> bool:
        """True when NewsAPI key is configured."""
        return bool(self.news_api_key)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
_settings_instance: Optional[Settings] = None


def get_settings() -> Settings:
    """Return the cached ``Settings`` singleton.

    The first call reads the environment; subsequent calls return the
    same immutable instance.
    """
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance


# Convenience re-export so callers can do ``from src.config.settings import settings``
settings: Settings = get_settings()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def validate_config(
    *,
    required_keys: Optional[List[str]] = None,
    allow_test_mode: bool = True,
    exit_on_error: bool = True,
) -> List[str]:
    """Validate that required API keys are present.

    Parameters
    ----------
    required_keys:
        Override the default ``REQUIRED_KEYS`` list.  If ``None`` the
        module default is used.
    allow_test_mode:
        When ``True`` (default) and ``TEST_MODE=1`` is set, validation
        becomes a no-op and only warnings are printed.
    exit_on_error:
        When ``True`` (default) the process exits with code ``1`` after
        printing missing keys.  Set to ``False`` if you prefer to handle
        the returned list of missing keys yourself.

    Returns
    -------
    List[str]
        Names of missing keys.  An empty list means everything is OK.

    Examples
    --------
    >>> from src.config.settings import validate_config
    >>> missing = validate_config(exit_on_error=False)
    >>> if missing:
    ...     print(f"Missing: {missing}")
    """
    if allow_test_mode and TEST_MODE:
        print("⚠️  TEST_MODE is active — skipping API-key validation.")
        return []

    keys_to_check = required_keys if required_keys is not None else REQUIRED_KEYS
    missing: List[str] = []

    for key in keys_to_check:
        value = os.getenv(key, "").strip()
        if not value or value.lower().startswith("your_"):
            missing.append(key)

    if missing:
        msg_lines = [
            "",
            "❌  Missing required environment variable(s):",
            "",
            *(f"   • {k}" for k in missing),
            "",
            "   Please copy .env.example → .env and fill in your real keys.",
            "   Docs: https://github.com/your-org/soxl_ultimate#configuration",
            "",
        ]
        full_msg = "\n".join(msg_lines)
        print(full_msg, file=sys.stderr)

        if exit_on_error:
            sys.exit(1)

    return missing


# ---------------------------------------------------------------------------
# Backward-compatible re-exports for code that expects flat constants
# ---------------------------------------------------------------------------
# These are kept at the bottom so the module can still be imported safely,
# but legacy code can do::
#
#   from src.config.settings import POLYGON_API_KEY, DISCORD_WEBHOOK_URL
#
MASSIVE_API_KEY: str = settings.massive_api_key
POLYGON_API_KEY: str = settings.polygon_api_key
ALPHA_VANTAGE_API_KEY: str = settings.alpha_vantage_api_key
OPENAI_API_KEY: str = settings.openai_api_key
GEMINI_API_KEY: str = settings.gemini_api_key
GOOGLE_API_KEY: str = settings.google_api_key
NEWS_API_KEY: str = settings.news_api_key
DISCORD_WEBHOOK_URL: str = settings.discord_webhook_url
TELEGRAM_BOT_TOKEN: str = settings.telegram_bot_token
FINNHUB_API_KEY: str = settings.finnhub_api_key
NOTION_API_KEY: str = settings.notion_api_key
NOTION_RESEARCH_DATABASE_ID: str = settings.notion_research_database_id
TV_USERNAME: str = settings.tv_username
TV_PASSWORD: str = settings.tv_password
SMTP_USERNAME: str = settings.smtp_username
SMTP_PASSWORD: str = settings.smtp_password
