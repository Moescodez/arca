"""ThesisIQ research-signal pipeline: decision log, dry run, track record, forecast scoring, weekly summary, stale
cache refresh and the test safety net. Prices here are ENGINEERING FIXTURES, not market data."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.learning import validation_outcomes as vo
from src.utils import alert_manager as am

REPO_DATA = (Path(__file__).resolve().parents[1] / "data").resolve()


def _evaluations(score=8.1, volume="Confirmed", bias="BULLISH"):
    return {"ticker": "FIXT", "final_thesis": {"tracking_score": score, "overall_bias": bias, "narrative": "Fixture narrative."},
            "technical": {"volume_confirmation": {"status": volume}}, "macro": {}}


# ------------------------------------------------------------------ safety net (tests/conftest.py)

def test_tests_never_touch_live_files_or_post():
    assert am.dry_run()
    for path in (am._DEDUPE_PATH, am.SIGNAL_LOG_PATH, am.ACCURACY_PATH, vo.ACCURACY_JSON, vo.OUTCOMES_JSONL, vo.WEEKLY_STATE):
        assert not path.resolve().is_relative_to(REPO_DATA), path
    from src.learning import journal_scoring as js
    from src.research import scenario_history as sh
    assert not js.VALIDATION_JSONL.resolve().is_relative_to(REPO_DATA)
    assert not sh._history_path("AMD").resolve().is_relative_to(REPO_DATA)


def test_reset_never_deletes_the_live_dedupe_file(monkeypatch):
    monkeypatch.setattr(am, "_DEDUPE_PATH", am._DEFAULT_DEDUPE_PATH)
    monkeypatch.setattr(Path, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("live file unlinked")))
    am.reset_dedupe_cache()


# ------------------------------------------------------------------ decision log

def test_every_hook_decision_is_logged_with_its_reason():
    from src.research.ticker_analyst_network import _maybe_send_high_conviction_alert

    now = datetime(2026, 11, 12, 13, 5, tzinfo=timezone.utc)                    # 08:05 ET: last completed session 11-11
    _maybe_send_high_conviction_alert(_evaluations(score=7.5), price=101.25, bar_date="2026-11-11", now=now)
    _maybe_send_high_conviction_alert(_evaluations(score=8.0, volume="Divergence/Warning"), price=101.25, bar_date="2026-11-11", now=now)
    rows = am.load_signal_log()
    assert [r["decision"] for r in rows] == ["below_threshold", "volume_not_confirmed"]
    assert rows[0]["price_at_signal"] == 101.25 and rows[0]["score"] == 7.5 and "7.5" in rows[0]["rule"]


def test_dry_run_builds_the_signal_but_posts_nothing(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook")
    with patch("src.utils.alert_manager.requests.post") as post:
        out = am.send_high_conviction_alert("FIXT", 8.2, "Fixture.", "Confirmed", overall_bias="BULLISH", price=55.0)
    post.assert_not_called()
    assert out["skipped_reason"] == "dry_run" and "Last close: 55.00" in out["message"] and "Track record" in out["message"]
    assert am.load_signal_log()[-1]["decision"] == "dry_run"


def test_a_sent_signal_is_logged_without_the_webhook(monkeypatch):
    monkeypatch.delenv(am.DRY_RUN_ENV, raising=False)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook/SECRET-TOKEN")
    ok = MagicMock(status_code=204)
    ok.raise_for_status = MagicMock()
    with patch("src.utils.alert_manager.requests.post", return_value=ok) as post:
        out = am.send_high_conviction_alert("FIXT", 8.2, "Fixture.", "Confirmed", price=55.0)
    assert out["sent"] and post.call_count == 1
    text = am.SIGNAL_LOG_PATH.read_text()
    assert '"decision": "sent"' in text and "SECRET-TOKEN" not in text and "discord.test" not in text


def test_failed_delivery_is_logged_with_status_not_url(monkeypatch):
    import requests

    monkeypatch.delenv(am.DRY_RUN_ENV, raising=False)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/hook/SECRET-TOKEN")
    bad = MagicMock(status_code=404)
    bad.raise_for_status.side_effect = requests.HTTPError(response=bad)
    with patch("src.utils.alert_manager.requests.post", return_value=bad):
        out = am.send_high_conviction_alert("FIXT", 8.2, "Fixture.", "Confirmed")
    assert out["skipped_reason"] == "delivery_failed" and am.load_signal_log()[-1]["decision"] == "delivery_failed"


def test_missing_or_stale_inputs_are_rejected_before_any_signal(monkeypatch):
    from src.research.ticker_analyst_network import _maybe_send_high_conviction_alert, signal_inputs_check

    now = datetime(2026, 11, 12, 13, 5, tzinfo=timezone.utc)
    sent = []
    monkeypatch.setattr(am, "send_high_conviction_alert", lambda **kw: sent.append(kw))
    strong = _evaluations(score=9.0)
    _maybe_send_high_conviction_alert(strong, price=0.0, bar_date="2026-11-11", now=now)        # the zero-price case
    _maybe_send_high_conviction_alert(strong, price=101.0, bar_date=None, now=now)
    _maybe_send_high_conviction_alert(strong, price=101.0, bar_date="2026-06-18", now=now)
    assert [r["decision"] for r in am.load_signal_log()] == ["invalid_inputs", "stale_inputs", "stale_inputs"] and sent == []
    assert signal_inputs_check(101.0, "2026-11-10", now) is None                                # one weekday behind: allowed
    assert signal_inputs_check(101.0, "2026-11-09", now) == "stale_inputs"
    monday = datetime(2026, 11, 16, 13, 5, tzinfo=timezone.utc)                                 # last completed: Fri 11-13
    assert signal_inputs_check(101.0, "2026-11-13", monday) is None and signal_inputs_check(101.0, "2026-11-11", monday) == "stale_inputs"


def test_annotated_rows_are_flagged_without_rewriting_the_log():
    import hashlib

    am.record_signal_decision({"ticker": "FIXT", "score": 5.0, "price_at_signal": 0.0, "decision": "below_threshold"})
    am.record_signal_decision({"ticker": "OKAY", "score": 6.0, "price_at_signal": 10.0, "decision": "below_threshold"})
    before = am.SIGNAL_LOG_PATH.read_bytes()
    first = before.split(b"\n")[0]
    am._signal_annotations_path().write_text(json.dumps({"line_sha256": hashlib.sha256(first).hexdigest(),
                                                         "classification": "test_pollution", "not_a_research_decision": True}) + "\n")
    rows = am.load_signal_log()
    assert rows[0]["annotation"]["classification"] == "test_pollution" and "annotation" not in rows[1]
    assert am.SIGNAL_LOG_PATH.read_bytes() == before


# ------------------------------------------------------------------ scoring

def _closes(days, values):
    return pd.Series(values, index=pd.to_datetime(days))


DAYS = ["2026-07-01", "2026-07-02", "2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10", "2026-07-13"]


def _entry(date, logged, lo, hi, ticker="FIXT", vid=None):
    return {"validation_id": vid or f"v_{ticker}_{date}_{logged[11:13]}", "ticker": ticker, "date": date, "logged_at": logged,
            "scenario_band_low_pct": lo, "scenario_band_high_pct": hi, "constructive_week_flag": False}


def test_scoring_uses_the_last_final_close_and_five_sessions_later():
    closes = _closes(DAYS, [100, 102, 104, 106, 108, 110, 98, 97])
    entries = [
        _entry("2026-07-02", "2026-07-02T13:00:00+00:00", -5, 5),     # before the open: base is 07-01 (100), +5 sessions = 07-09 (110)
        _entry("2026-07-02", "2026-07-02T15:00:00+00:00", -1, 1),     # same ticker and date: ignored (first logged wins)
        _entry("2026-07-02", "2026-07-02T22:30:00+00:00", 0, 2, ticker="LATE"),
        _entry("2026-07-09", "2026-07-09T13:00:00+00:00", -3, 3),     # week not complete in the fixture: pending
        _entry("2026-07-02", "2026-07-02T13:00:00+00:00", 1, 9, ticker="PLTR AMD"),   # a malformed multi-ticker row
    ]
    out = vo.score_entries(entries, lambda t: closes)
    by = {(r["ticker"], r["date"]): r for r in out["scored"]}
    first = by[("FIXT", "2026-07-02")]
    assert first["base_date"] == "2026-07-01" and first["end_date"] == "2026-07-09"
    assert first["return_pct"] == 10.0 and first["band_hit"] is False and first["miss"] == "above" and first["tilt"] == "flat"
    late = by[("LATE", "2026-07-02")]                                   # logged after the 07-02 close: base is 07-02 (102)
    assert late["base_date"] == "2026-07-02" and late["end_date"] == "2026-07-10" and late["tilt"] == "up" and late["tilt_correct"] is False
    assert len(out["scored"]) == 2 and len(out["pending"]) == 1


def test_summary_rates_and_non_overlapping_sample():
    rows = [{"ticker": "A", "date": f"2026-07-{d:02d}", "end_date": f"2026-07-{d + 7:02d}", "return_pct": r, "band_low_pct": -2.0,
             "band_high_pct": 2.0, "band_hit": -2 <= r <= 2, "miss": "above" if r > 2 else "below" if r < -2 else None,
             "tilt": "flat", "tilt_correct": None, "up_week": r > 0, "constructive_week_flag": False}
            for d, r in zip(range(1, 11), [1, 3, -3, 0.5, 1, 1, 1, 1, 1, 1])]
    for r in rows:
        r["method"] = "v2_reference"
    s = vo.summarise({"scored": rows, "pending": ["x"], "unpriced": []}, now=datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert s["overall"]["n"] == 10 and s["overall"]["hit_rate"] == 0.8 and s["overall"]["above_rate"] == 0.1
    assert s["overall"]["zero_centred_rate"] == 0.8 and s["overall"]["coverage_minus_zero_centred_pts"] == 0.0
    assert s["non_overlapping"]["n"] == 2 and s["pending"] == 1 and s["overall"]["constructive_true"] == 0
    assert len(s["non_overlapping_offset_rates"]) == 5 and s["legacy_v1"]["overall"] == {"n": 0}


def test_run_scoring_writes_derived_files_only(tmp_path):
    source = tmp_path / "validation_scores.jsonl"
    source.write_text(json.dumps(_entry("2026-07-02", "2026-07-02T13:00:00+00:00", -5, 12)) + "\n")
    before = source.read_text()
    closes = _closes(DAYS, [100, 102, 104, 106, 108, 110, 98, 97])
    summary = vo.run_scoring(lambda t: closes, source=source)
    assert source.read_text() == before
    assert summary["overall"] == {"n": 0}                      # a schema-1 forecast never reaches the headline
    assert summary["legacy_v1"]["overall"]["hit_rate"] == 1.0 and vo.ACCURACY_JSON.is_file()
    assert vo.OUTCOMES_JSONL.read_text().count("\n") == 1 and summary["journal_integrity"]["status"] == "no_chained_rows_yet"
    line = am.track_record_line("FIXT")
    assert "Earlier ranges contained the move 100% of 1 weeks" in line and "not a valid test" in line


def test_track_record_without_scores_says_so():
    assert am.track_record_line("FIXT") == "Track record: forecasts not scored yet."


# ------------------------------------------------------------------ weekly summary

def _summary():
    closes = _closes(DAYS, [100, 102, 104, 106, 108, 110, 98, 97])
    return vo.summarise(vo.score_entries([_entry("2026-07-02", "2026-07-02T13:00:00+00:00", -5, 12)], lambda t: closes))


def test_weekly_summary_sends_once_per_week(monkeypatch):
    monkeypatch.delenv(am.DRY_RUN_ENV, raising=False)
    sent = []
    monkeypatch.setattr(am, "post_discord_embed", lambda embed, content=None: (sent.append(embed) or True, 204))
    now = datetime(2026, 11, 16, 13, tzinfo=timezone.utc)
    assert vo.send_weekly_summary(_summary(), now=now)["sent"] is True
    assert vo.send_weekly_summary(_summary(), now=now)["reason"] == "already_sent_this_week"
    assert len(sent) == 1 and "weekly forecast check" in sent[0]["title"].lower()
    assert "Constructive-week flag: never set" in sent[0]["description"]


def test_weekly_summary_dry_run_posts_nothing(monkeypatch):
    monkeypatch.setattr(am, "post_discord_embed", lambda *a, **k: (_ for _ in ()).throw(AssertionError("posted")))
    out = vo.send_weekly_summary(_summary(), now=datetime(2026, 11, 16, tzinfo=timezone.utc))
    assert out["reason"] == "dry_run" and not vo.WEEKLY_STATE.exists()


# ------------------------------------------------------------------ stale cache refresh

def test_stale_cache_is_refetched_and_falls_back_honestly(monkeypatch):
    from src.data_fetchers import ohlcv_cache as oc

    stale = pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime(["2026-06-13"]))
    fresh = pd.DataFrame({"Close": [2.0]}, index=pd.to_datetime(["2026-11-10"]))
    monkeypatch.setattr(oc, "read_cache", lambda *a, **k: (stale, {"cached_at": "2026-06-13T00:00:00+00:00"}))
    monkeypatch.setattr(oc, "write_cache", lambda *a, **k: None)

    class Fetcher:
        result = fresh

        def get_data_with_meta(self, *a, **k):
            return MagicMock(dataframe=Fetcher.result, source="yahoo", failure_message=lambda t: "fixture failure")

    monkeypatch.setattr("src.data_fetchers.yahoo_fetcher.YahooDataFetcher", Fetcher)
    df, info = oc.fetch_with_cache("FIXT", "6mo", "1d", prefer_cache=True)
    assert df.iloc[-1, 0] == 1.0 and info["cache_stale"] is True                      # old behaviour kept by default
    df, info = oc.fetch_with_cache("FIXT", "6mo", "1d", prefer_cache=True, refresh_if_stale=True)
    assert df.iloc[-1, 0] == 2.0 and info.get("refreshed_stale_cache") is True
    Fetcher.result = pd.DataFrame()
    df, info = oc.fetch_with_cache("FIXT", "6mo", "1d", prefer_cache=True, refresh_if_stale=True)
    assert df.iloc[-1, 0] == 1.0 and info["cache_stale"] is True and info["refresh_failed"]
