"""ThesisIQ forecast record, schema 2: reference price logged and checked, scoring from it, hash chain, legacy split.
Prices here are ENGINEERING FIXTURES, not market data."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from src.learning import journal_scoring as js
from src.learning import validation_outcomes as vo
from src.utils import alert_manager as am

DAYS = ["2026-07-01", "2026-07-02", "2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10", "2026-07-13"]
CLOSES = pd.Series([100, 102, 104, 106, 108, 110, 98, 97], index=pd.to_datetime(DAYS), dtype=float)


def _v2(ref, check="fresh", base_date="2026-07-01", lo=-5.0, hi=12.0, ticker="FIXT", logged="2026-07-02T13:00:00+00:00",
        status="current"):
    return {"validation_id": f"v2_{ticker}_{ref}_{check}_{status}", "ticker": ticker, "date": logged[:10], "logged_at": logged,
            "scenario_band_low_pct": lo, "scenario_band_high_pct": hi, "constructive_week_flag": False,
            "schema_version": "2", "reference_price": ref, "reference_check": check, "scoring_base_date": base_date,
            "input_status": status}


# ------------------------------------------------------------------ scoring

def test_fresh_v2_forecast_is_scored_from_its_logged_reference_price():
    out = vo.score_entries([_v2(100.05)], lambda t: CLOSES)
    (row,) = out["scored"]
    assert row["method"] == "v2_reference" and row["base_close"] == 100.05 and row["end_date"] == "2026-07-09"
    assert row["return_pct"] == round((110 / 100.05 - 1) * 100, 3) and row["band_hit"] is True
    assert row["zero_centred_hit"] is False                      # |9.95| > half of the 17-point width


def test_stale_or_unverified_v2_forecasts_are_excluded_and_counted_never_scored():
    entries = [_v2(92.0, check="stale_or_unverified", ticker="A"), _v2(None, check="no_reference_price", ticker="B"),
               _v2(100.0, base_date="2026-06-30", ticker="C")]
    out = vo.score_entries(entries, lambda t: CLOSES)
    assert out["scored"] == [] and sorted(e["reason"] for e in out["excluded"]) == [
        "base_date_mismatch", "no_reference_price", "stale_or_unverified"]
    s = vo.summarise(out, now=datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert s["overall"] == {"n": 0} and s["excluded"] == {"stale_or_unverified": 1, "no_reference_price": 1, "base_date_mismatch": 1}


def test_headline_uses_only_v2_and_legacy_is_reported_apart():
    legacy = {"validation_id": "v1", "ticker": "OLD", "date": "2026-07-02", "logged_at": "2026-07-02T13:00:00+00:00",
              "scenario_band_low_pct": -5, "scenario_band_high_pct": 12, "constructive_week_flag": False}
    s = vo.summarise(vo.score_entries([legacy, _v2(100.0)], lambda t: CLOSES), now=datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert s["overall"]["n"] == 1 and list(s["per_ticker"]) == ["FIXT"]
    assert s["legacy_v1"]["overall"]["n"] == 1 and "not a valid test" in s["legacy_v1"]["note"]
    assert s["schema"].endswith("v2") and "not directional accuracy" in s["metric_note"]


def test_stale_inputs_are_scored_apart_never_in_the_headline():
    entries = [_v2(100.0, ticker="OK"), _v2(100.0, ticker="OLDATR", status="stale_atr"),
               _v2(100.0, ticker="NOSTATUS", status=None)]
    s = vo.summarise(vo.score_entries(entries, lambda t: CLOSES), now=datetime(2026, 7, 20, tzinfo=timezone.utc))
    assert list(s["per_ticker"]) == ["OK"] and s["stale_inputs"]["overall"]["n"] == 2
    assert s["stale_inputs"]["by_status"] == {"stale_atr": 1, "unverified_inputs": 1}


def test_input_age_rules_flag_a_june_atr_and_october_levels():
    as_of = {"atr_14": {"as_of": "2026-06-12"}, "levels": {"as_of": "2026-10-12"}}
    out = js.input_status(as_of, "2026-11-11")
    assert out["input_status"] == "stale_atr+stale_levels" and out["atr_age_sessions"] > 100 and out["levels_age_sessions"] == 22
    assert js.input_status({"atr_14": {"as_of": "2026-11-10"}, "levels": {"as_of": "2026-11-02"}}, "2026-11-11")["input_status"] == "current"
    assert js.input_status({}, "2026-11-11")["input_status"] == "atr_unverified+levels_unverified"


def test_reported_text_says_coverage_and_shows_the_zero_centred_benchmark(tmp_path):
    s = vo.summarise(vo.score_entries([_v2(100.0)], lambda t: CLOSES), now=datetime(2026, 7, 20, tzinfo=timezone.utc))
    embed = vo.weekly_embed(s)
    assert "Range coverage" in embed["description"] and "centred on zero" in embed["description"]
    assert "coverage is not directional accuracy" in embed["footer"]["text"]
    assert "Range coverage (method v2)" in vo.format_accuracy_console(s)
    am.ACCURACY_PATH.parent.mkdir(parents=True, exist_ok=True)
    am.ACCURACY_PATH.write_text(json.dumps(s))
    line = am.track_record_line("FIXT")
    assert line.startswith("Track record (range coverage, not direction)") and "centred on zero" in line


# ------------------------------------------------------------------ logging

@pytest.fixture
def journal(tmp_path, monkeypatch):
    path = tmp_path / "validation_scores.jsonl"
    monkeypatch.setattr(js, "JOURNAL_ROOT", tmp_path)
    monkeypatch.setattr(js, "VALIDATION_JSONL", path)
    monkeypatch.setattr(vo, "yahoo_closes", lambda t: CLOSES)
    import src.data_fetchers.ohlcv_cache as oc
    monkeypatch.setattr(oc, "fetch_with_cache", lambda *a, **k: (pd.DataFrame(), "test: no network"))
    return path


def _enriched(ref):
    return lambda _t: {"scenario_band_low_pct": -4.0, "scenario_band_high_pct": 6.0, "reference_price": ref,
                       "range_generated_at": "2026-07-02T12:59:59+00:00", "range_inputs": {"atr_14": 3.1}}


def test_logging_records_reference_price_and_checks_it_against_the_scorer_close(journal, monkeypatch):
    monkeypatch.setattr(js, "datetime", _FixedDatetime)
    monkeypatch.setattr(js, "_enrich_from_synthesis", _enriched(102.05))
    fresh = js.log_validation_entry("FIXT")
    monkeypatch.setattr(js, "_enrich_from_synthesis", _enriched(95.0))
    stale = js.log_validation_entry("FIXT")
    assert fresh["schema_version"] == "2" and fresh["reference_price"] == 102.05 and fresh["reference_check"] == "fresh"
    assert fresh["input_status"] == "atr_unverified+levels_unverified"          # no as-of dates supplied: never assumed current
    assert fresh["scoring_base_date"] == "2026-07-02" and fresh["scoring_base_close"] == 102.0   # logged after the 07-02 close
    assert stale["reference_check"] == "stale_or_unverified" and stale["reference_gap_pct"] == round((95 / 102 - 1) * 100, 3)
    manual = js.log_validation_entry("FIXT", scenario_band_low_pct=-1.0, scenario_band_high_pct=1.0)
    assert manual["reference_check"] == "manual_range_no_reference" and manual["reference_price"] is None
    assert manual["input_status"] == "manual_range"


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        moment = datetime(2026, 7, 2, 22, 30, tzinfo=timezone.utc)
        return moment if tz else moment.replace(tzinfo=None)


def test_enrichment_passes_the_same_expectancy_into_the_synthesis(monkeypatch):
    import src.app.ticker_terminal as tt
    import src.research.analyst_synthesis as asyn
    import src.research.weekly_expectancy as we

    expectancy = {"current_price": 55.5, "generated_at": "t", "atr_14": 1.2, "inputs_used": {"atr_source": "technicals_cache"},
                  "evaluation": {"technical_bias": "bullish", "fundamental_tilt": "missing"}, "weekly_range_pct": {"low": -2, "high": 3}}
    seen = {}
    monkeypatch.setattr(tt, "load_ticker_record", lambda t: {"risk_plan": {"current_price": 55.5, "updated_at": "2026-10-12T02:08:01+00:00"}})
    monkeypatch.setattr(js, "_input_as_of", lambda t, rec, exp: {"input_as_of": {"levels": {"as_of": rec["risk_plan"]["updated_at"][:10]}}})
    monkeypatch.setattr(we, "compute_weekly_expectancy", lambda t, rec, risk_plan=None: expectancy)

    def fake_synthesis(t, rec, weekly_expectancy=None):
        seen["expectancy"] = weekly_expectancy
        return {"expected_move_pct": {"scenario_band_low_pct": -2, "scenario_band_high_pct": 3}}

    monkeypatch.setattr(asyn, "build_analyst_synthesis", fake_synthesis)
    out = js._enrich_from_synthesis("FIXT")
    assert seen["expectancy"] is expectancy and out["reference_price"] == 55.5
    assert out["range_inputs"]["atr_source"] == "technicals_cache" and out["scenario_band_high_pct"] == 3
    assert out["input_as_of"]["levels"]["as_of"] == "2026-10-12"


def test_input_as_of_reads_each_source(monkeypatch):
    import src.research.chart_indicators as ci
    import src.research.ticker_data as td

    artifacts = {"unified_state.json": {"market_data": {"last_close": 136.27, "last_bar_date": "2026-11-11"}},
                 "risk_plan.json": {"generated_at": "2026-11-12T13:03:15+00:00",
                                    "risk_plan": {"target_price": 129.41, "invalidation_price": 151.95, "updated_at": "2026-10-12T02:08:01+00:00"}}}
    monkeypatch.setattr(td, "load_artifact", lambda t, name: artifacts.get(name))
    monkeypatch.setattr(ci, "load_indicators_cache", lambda t, tf: {"bar_date": "2026-06-18 00:00:00"})
    rec = {"risk_plan": {"current_price": 136.27, "updated_at": "2026-10-12T02:08:01+00:00", "target_source": "support",
                         "invalidation_source": "ema_20"}}
    exp = {"current_price": 136.27, "inputs_used": {"atr_source": "technicals_cache"}, "research_target": 129.41, "invalidation_level": 151.95}
    out = js._input_as_of("COIN", rec, exp)["input_as_of"]
    assert out["reference_price"] == {"source": "risk_plan.current_price", "as_of": "2026-11-11", "as_of_method": out["reference_price"]["as_of_method"]}
    assert out["atr_14"] == {"source": "technicals_cache", "as_of": "2026-06-18"}
    # levels are dated by the file that holds them (recomputed 2026-11-12), not by the unmaintained updated_at field
    assert out["levels"]["as_of"] == "2026-11-12" and out["levels"]["plan_updated_at_field"] == "2026-10-12T02:08:01+00:00"
    other = dict(exp, research_target=140.0)
    assert js._input_as_of("COIN", rec, other)["input_as_of"]["levels"]["as_of"] is None   # not the levels used: unverified


# ------------------------------------------------------------------ hash chain

def test_chain_seals_legacy_rows_and_detects_any_later_edit(journal, monkeypatch):
    journal.write_text('{"validation_id": "legacy1"}\n{"validation_id": "legacy2"}\n')
    monkeypatch.setattr(js, "_enrich_from_synthesis", _enriched(None))
    js.log_validation_entry("FIXT")
    js.log_validation_entry("FIXT")
    ok = js.verify_chain(journal)
    assert ok["status"] == "ok" and ok["rows"] == 4 and ok["chained_rows"] == 2 and ok["first_chained_line"] == 3

    lines = journal.read_text().splitlines(keepends=True)
    tampered = journal.with_name("tampered.jsonl")
    tampered.write_text(lines[0].replace("legacy1", "legacyX") + "".join(lines[1:]))
    broken = js.verify_chain(tampered)
    assert broken["status"] == "broken" and [b["line"] for b in broken["breaks"]] == [3, 4]

    tampered.write_text("".join(lines[:2]) + lines[2].replace('"FIXT"', '"EDIT"') + lines[3])
    assert [b["line"] for b in js.verify_chain(tampered)["breaks"]] == [4]


def test_append_refuses_a_journal_without_a_trailing_newline(journal, monkeypatch):
    journal.write_text('{"validation_id": "partial"}')
    monkeypatch.setattr(js, "_enrich_from_synthesis", _enriched(None))
    with pytest.raises(RuntimeError, match="newline"):
        js.log_validation_entry("FIXT")
    assert journal.read_text() == '{"validation_id": "partial"}'


def test_method_v2_1_builds_the_range_on_the_scorer_close_and_logs_the_live_quote(journal, monkeypatch, tmp_path):
    """Forecast method v2.1 (off by default): the range's reference is the scorer's last final close, so it is fresh."""
    import src.app.ticker_terminal as tt
    import src.research.analyst_synthesis as asyn
    import src.research.weekly_expectancy as we

    assert js.reference_basis() in ("live_quote", "last_final_close")
    cfg = tmp_path / "thesisiq_forecast.json"
    monkeypatch.setattr(js, "FORECAST_CONFIG", cfg)
    assert js.reference_basis() == "live_quote"                        # no config: method v2 unchanged
    cfg.write_text('{"reference_basis": "last_final_close"}')
    monkeypatch.setattr(js, "datetime", _FixedDatetime)                 # 2026-07-02 22:30 UTC: the 07-02 close is final
    monkeypatch.setattr(tt, "load_ticker_record", lambda t: {"current_price": 95.0, "risk_plan": {"current_price": 95.0}})
    seen = {}

    def fake_expectancy(t, rec, risk_plan=None):
        seen["price"] = (rec["current_price"], risk_plan["current_price"])
        return {"current_price": risk_plan["current_price"], "generated_at": "t", "inputs_used": {}, "evaluation": {}}

    monkeypatch.setattr(we, "compute_weekly_expectancy", fake_expectancy)
    monkeypatch.setattr(asyn, "build_analyst_synthesis", lambda t, rec, weekly_expectancy=None:
                        {"expected_move_pct": {"scenario_band_low_pct": -3, "scenario_band_high_pct": 4}})
    monkeypatch.setattr(js, "_input_as_of", lambda t, rec, exp: {"input_as_of": {"reference_price": {}, "levels": {}}})
    row = js.log_validation_entry("FIXT")
    assert seen["price"] == (102.0, 102.0)                              # the 07-02 scorer close, not the 95.0 live quote
    assert row["reference_price"] == 102.0 and row["reference_check"] == "fresh"
    assert row["forecast_method"] == "v2.1" and row["reference_basis"] == "last_final_close"
    assert row["live_quote_at_logging"] == 95.0
    assert row["input_as_of"]["reference_price"]["as_of"] == "2026-07-02"
    monkeypatch.setattr(js, "_scorer_base_close", lambda t, now: None)  # no scorer close: falls back and says so
    fallback = js.log_validation_entry("FIXT")
    assert fallback["reference_basis"] == "live_quote_fallback" and fallback["reference_check"] == "stale_or_unverified"


def test_logging_refreshes_a_close_series_that_lacks_the_latest_final_close(monkeypatch):
    """2026-11-20: the cached series of four tickers ended two sessions back; logging must use the latest final close."""
    import src.data_fetchers.ohlcv_cache as oc
    stale = CLOSES.iloc[:-1]                                              # ends 2026-07-10 (a Friday)
    fresh = pd.DataFrame({"Close": CLOSES.values}, index=CLOSES.index)    # includes Monday 2026-07-13
    monkeypatch.setattr(vo, "yahoo_closes", lambda t: stale)
    calls = []
    monkeypatch.setattr(oc, "fetch_with_cache", lambda *a, **k: (calls.append(k) or fresh, "fresh"))
    at = datetime(2026, 7, 14, 13, 5, tzinfo=timezone.utc)                # Tuesday 08:05 ET: Monday's close is final
    assert js._scorer_base_close("FIXT", at) == ("2026-07-13", 97.0) and calls and calls[0]["prefer_cache"] is False
    calls.clear()
    monkeypatch.setattr(vo, "yahoo_closes", lambda t: CLOSES)
    assert js._scorer_base_close("FIXT", at) == ("2026-07-13", 97.0) and not calls   # current series: no refetch
