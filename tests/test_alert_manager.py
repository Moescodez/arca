"""Tests for src.utils.alert_manager — mocked HTTP, no real sends."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from src.utils import alert_manager as am


@pytest.fixture(autouse=True)
def _clean_dedupe(monkeypatch):
    # tests/conftest.py already points every alert file at a temporary folder; these tests exercise mocked sends.
    monkeypatch.delenv("THESISIQ_ALERTS_DRY_RUN", raising=False)
    am.reset_dedupe_cache()
    yield
    am.reset_dedupe_cache()


class TestAlertDedupe:
    def test_should_send_when_no_prior_alert(self):
        assert am.should_send_alert("QQQ") is True

    def test_dedupe_blocks_repeat_within_window(self):
        am._record_alert("QQQ")
        assert am.should_send_alert("QQQ") is False

    def test_dedupe_allows_after_window(self):
        from datetime import datetime, timedelta, timezone

        old_ts = (datetime.now(timezone.utc) - timedelta(hours=5)).replace(microsecond=0).isoformat()
        am._save_dedupe({"SPY": old_ts})
        assert am.should_send_alert("SPY") is True


class TestSendHighConvictionAlert:
    def test_skips_when_no_channels(self):
        with patch.dict(os.environ, {}, clear=True):
            result = am.send_high_conviction_alert(
                "NVDA",
                8.2,
                "Research narrative for monitoring.",
                "Confirmed",
            )
        assert result["sent"] is False
        assert result["skipped_reason"] == "no_channels"

    def test_discord_send_mocked(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()

        with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.test/hook"}, clear=False):
            with patch("src.utils.alert_manager.requests.post", return_value=mock_resp) as post:
                result = am.send_high_conviction_alert(
                    "AMD",
                    8.0,
                    "AMD synthesis shows constructive alignment.",
                    "Confirmed",
                    overall_bias="BULLISH",
                )

        assert result["sent"] is True
        assert result["channels"]["discord"] is True
        post.assert_called_once()
        payload = post.call_args.kwargs.get("json") or post.call_args[0][1]
        embed = payload["embeds"][0]
        assert "AMD" in embed["title"]
        assert "buy" not in embed["description"].lower()
        assert "sell" not in embed["description"].lower()

    def test_dedupe_prevents_second_send(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()

        with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.test/hook"}, clear=False):
            with patch("src.utils.alert_manager.requests.post", return_value=mock_resp):
                first = am.send_high_conviction_alert("PLTR", 8.5, "Narrative one.", "Confirmed")
                second = am.send_high_conviction_alert("PLTR", 8.5, "Narrative two.", "Confirmed")

        assert first["sent"] is True
        assert second["sent"] is False
        assert second["skipped_reason"] == "dedupe"

    def test_telegram_send_mocked(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()

        env = {
            "TELEGRAM_BOT_TOKEN": "token123",
            "TELEGRAM_CHAT_ID": "chat456",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("src.utils.alert_manager.requests.post", return_value=mock_resp) as post:
                result = am.send_high_conviction_alert("MSFT", 7.8, "MSFT narrative.", "Confirmed")

        assert result["sent"] is True
        assert result["channels"]["telegram"] is True
        url = post.call_args.args[0]
        assert "api.telegram.org" in url
