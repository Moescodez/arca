"""Arca 5-Agent Desk v1: sizer, trend/pullback math, catalyst grades and the journal (synthetic inputs only)."""
import json
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.desk import five_agent as A  # noqa: E402

CFG = A.load(A.CONFIG)
DAY, SW = CFG["day"], CFG["swing"]
FEES = A.load(A.RISK_CONFIG)["fees"]


# ---------- Agent 3 day sizer
def test_sizer_uses_min_of_fixed_and_one_percent_and_quarter_atr_stop():
    z = A.size_day(50.0, 2.0, DAY, 25000)
    assert z["risk_usd"] == 250.0                    # min($400, 1% of $25k)
    assert z["stop_distance"] == 0.5                 # 0.25 x ATR14
    assert z["shares"] == 500 and z["position_risk_usd"] == 250.0
    assert z["stop_price"] == 49.5 and z["stop_bps"] == 100.0
    assert not z["size_capped_by_iml"]


def test_sizer_fixed_dollar_binds_on_a_large_account():
    z = A.size_day(100.0, 4.0, DAY, 100000)
    assert z["risk_usd"] == 400.0 and z["shares"] == 400


def test_sizer_iml_cushion_caps_deterministically():
    z = A.size_day(20.0, 0.2, DAY, 25000)            # 250 / 0.05 = 5000 sh = $100k notional
    assert z["size_capped_by_iml"]
    assert z["shares"] == math.floor(0.75 * 25000 * 4 / 20)
    assert z["iml_cushion_pct"] >= DAY["iml_min_cushion_pct"] - 1e-9


def test_sizer_flags_risk_below_floor_and_rejects_bad_input():
    cfg = {**DAY, "fixed_dollar_risk_usd": 50}
    assert A.size_day(50, 2, cfg, 25000)["below_min_risk_pct"]
    with pytest.raises(ValueError):
        A.size_day(50, 0, DAY, 25000)


def test_sizer_has_no_size_override_parameter():
    import inspect
    assert set(inspect.signature(A.size_day).parameters) == {"entry", "atr14", "cfg", "account", "open_notional"}


# ---------- Agent 1 catalyst grades
def test_catalyst_grades_and_rumour_penalty():
    top = A.grade_catalyst({"type": "earnings_beat_raise", "confirmed_source": True, "fresh": True, "large_surprise": True})
    assert top["grade"] == "A+"
    rumour = A.grade_catalyst({"type": "ma_target", "confirmed_source": False, "fresh": True})
    assert rumour["grade"] == "B+"
    assert A.grade_catalyst({"type": "none", "confirmed_source": False})["grade"] == "C-"
    assert A.grade_catalyst({"type": "downgrade", "confirmed_source": True})["bearish_type"]
    assert A.grade_at_least("B", "B-") and not A.grade_at_least("C+", "B-")


# ---------- Agent 2 day gate
def test_market_gate_blocks_on_risk_off_and_blocking_macro():
    mkt = {"SPY": {"prev_close": 100, "open": 99, "last": 98, "atr14": 2}, "QQQ": {"prev_close": 100, "open": 99.5, "last": 99}}
    g = A.market_gate(mkt, DAY, 3)
    assert g["verdict"] == "NO_TRADE_DAY" and any("risk-off" in r for r in g["reasons"])
    ok = {"SPY": {"prev_close": 100, "open": 100.5, "last": 101, "atr14": 2},
          "QQQ": {"prev_close": 100, "open": 100.2, "last": 100.1}, "macro": [{"name": "CPI", "blocking": False}]}
    assert A.market_gate(ok, DAY, 1)["verdict"] == "TRADE_DAY"
    assert A.market_gate({**ok, "macro": [{"name": "FOMC", "blocking": True}]}, DAY, 1)["verdict"] == "NO_TRADE_DAY"
    assert A.market_gate(ok, DAY, 0)["verdict"] == "NO_TRADE_DAY"


def test_day_stock_checks():
    s = {"open": 52, "prev_close": 50, "atr14": 2, "or5_high": 53, "or5_close": 52.8, "vol_5m": 300000,
         "avg_vol_5m_14d": 100000, "resistance_levels": [60]}
    c = A.day_stock_checks(s, DAY)
    assert c["pass"] and c["gap_atr"] == 1.0 and c["rvol_5m"] == 3.0 and c["entry"] == 53.01
    bad = A.day_stock_checks({**s, "or5_close": 51.9, "resistance_levels": [53.5]}, DAY)
    assert not bad["pass"] and len(bad["fails"]) == 2


# ---------- Agent 2 swing trend / pullback (ATR and percent, no oscillators)
def _bars(n=300, drift=0.003, pull_step=0.003, pull_n=10, tight_n=5):
    b = [{"h": 100 * (1 + drift) ** i * 1.01, "l": 100 * (1 + drift) ** i * 0.99, "c": 100 * (1 + drift) ** i}
         for i in range(n - pull_n - tight_n)]
    c = b[-1]["c"]
    for _ in range(pull_n):                                   # orderly pullback, normal 2% ranges
        c *= 1 - pull_step
        b.append({"h": c * 1.01, "l": c * 0.99, "c": c})
    for _ in range(tight_n):                                  # tight consolidation, 0.6% ranges
        b.append({"h": c * 1.003, "l": c * 0.997, "c": c})
    return b


SPY = [100 * 1.0005 ** i for i in range(300)]


def test_atr_is_simple_mean_true_range():
    bars = [{"h": 11, "l": 9, "c": 10}, {"h": 12, "l": 10, "c": 11}, {"h": 11.5, "l": 8, "c": 9}]
    assert A.atr(bars, 2) == ((12 - 10) + (11.5 - 8)) / 2
    assert A.atr(bars, 3) is None


def test_trend_filter_passes_uptrend_with_atr_pullback_and_contraction():
    r = A.trend_filter(_bars(), SPY, SW)
    assert r["status"] == "PASS", r
    v = r["values"]
    assert 1.0 <= v["pullback_atr"] <= 3.0 and v["pullback_pct"] <= 15 and v["atr5_to_atr14"] <= 0.85
    closes = [b["c"] for b in _bars()]
    assert math.isclose(v["sma50"], sum(closes[-50:]) / 50, rel_tol=1e-6) and v["sma200"] < v["sma60"] < v["sma50"]
    assert "roc_pct" not in v and not any("roc" in k or "rsi" in k or "macd" in k for k in r["checks"])


def test_trend_filter_rejects_no_pullback_too_deep_and_no_contraction():
    at_high = A.trend_filter(_bars(pull_step=0.0), SPY, SW)
    assert at_high["status"] == "FAIL" and not at_high["checks"]["pullback_in_atr_band"]
    deep = A.trend_filter(_bars(pull_step=0.02), SPY, SW)
    assert not deep["checks"]["pullback_in_atr_band"]
    loose = _bars()
    for x in loose[-5:]:
        x["h"], x["l"] = x["c"] * 1.012, x["c"] * 0.988
    assert not A.trend_filter(loose, SPY, SW)["checks"]["range_contracting"]


def test_trend_filter_rejects_a_close_below_the_50dma():
    """v1.1 (owner 2026-12-11): a pullback below the 50-DMA already meets the swing exit, so it is not an entry,
    even when every other check passes (the AMZN shape of 2026-12-10)."""
    ok = A.trend_filter(_bars(), SPY, SW)
    assert ok["checks"]["close_above_sma50"] and ok["values"]["close"] > ok["values"]["sma50"]
    slow = A.trend_filter(_bars(drift=0.0015), SPY, SW)
    assert slow["status"] == "FAIL" and [k for k, v in slow["checks"].items() if not v] == ["close_above_sma50"]
    assert slow["values"]["sma200"] < slow["values"]["close"] < slow["values"]["sma50"]


def test_trend_filter_fails_a_downtrend_and_needs_history():
    down = [{"h": 200 * 0.998 ** i * 1.01, "l": 200 * 0.998 ** i * 0.99, "c": 200 * 0.998 ** i} for i in range(300)]
    r = A.trend_filter(down, SPY, SW)
    assert r["status"] == "FAIL" and not r["checks"]["sma50_over_sma200"] and not r["checks"]["rs_vs_spy_positive"]
    assert A.trend_filter(down[:150], SPY, SW)["status"] == "NEEDS_INPUT"


def test_trend_filter_is_point_in_time():
    b = _bars()
    cut = A.trend_filter(b, SPY, SW)
    later = A.trend_filter(b + [{"h": 999, "l": 1, "c": 500}] * 5, SPY + [1.0] * 5, SW)
    assert A.trend_filter(b[:], SPY[:], SW) == cut and later != cut   # only bars up to the last one are used


# ---------- Agent 1/3 swing
def test_earnings_flag_blocks_inside_hold_and_unknown():
    today = date(2026, 12, 10)
    assert A.earnings_flag("2027-01-07", date(2027, 1, 20), today)["status"] == "BLOCK"
    assert A.earnings_flag("2027-02-25", date(2027, 1, 20), today)["status"] == "OK"
    assert A.earnings_flag(None, date(2027, 1, 20), today)["status"] == "BLOCK"


def test_pick_contract_prefers_70_delta_in_window_and_prices_at_ask():
    today = date(2026, 12, 10)
    q = "2026-12-10T15:30-05:00"
    chain = [{"expiry": "2027-01-15", "strike": 90, "bid": 12.0, "ask": 12.4, "delta": 0.71, "open_interest": 500, "quote_time": q},
             {"expiry": "2027-01-15", "strike": 100, "bid": 5.0, "ask": 5.2, "delta": 0.52, "open_interest": 900, "quote_time": q},
             {"expiry": "2026-12-26", "strike": 90, "bid": 11.0, "ask": 11.2, "delta": 0.74, "open_interest": 900, "quote_time": q},
             {"expiry": "2027-01-15", "strike": 85, "bid": 14.0, "ask": 17.0, "delta": 0.78, "open_interest": 900, "quote_time": q}]
    r = A.pick_contract(chain, today, SW, None, FEES, 25000)
    assert r["contract"]["strike"] == 90 and r["contract"]["dte"] == 36
    assert r["r_per_contract_usd"] > 1240                       # ask x 100 + fees
    assert r["status"] == "REJECTED_OVER_BUDGET" and r["contracts"] == 0      # $500 sleeve budget
    big = A.pick_contract(chain, today, SW, None, FEES, 100000)
    assert big["status"] == "SIZED" and big["contracts"] == 1
    assert A.pick_contract([{**chain[0], "right": "P"}], today, SW, None, FEES, 25000)["status"] == "NO_CONTRACT"
    assert A.pick_contract(chain, today, SW, None, FEES, 100000, spot=101.0)["contract"]["strike"] == 90
    otm = A.pick_contract(chain[:1], today, SW, None, FEES, 100000, spot=89.0)
    assert otm["status"] == "NO_CONTRACT" and "not in the money" in otm["rejected"][0][2]
    stale = A.pick_contract(chain[:1], today, SW, None, FEES, 100000, spot=110.0)
    assert "ask below intrinsic: stale or wrong quote" in stale["rejected"][0][2]


def test_red_team_always_three_and_sector_overlap():
    assert len(A.red_team([], A.DAY_GENERIC)) == 3
    assert A.red_team(["a", "a", "b", "c", "d"], A.DAY_GENERIC) == ["a", "b", "c"]
    o = A.sector_overlap("AMD", [{"ticker": "NVDA"}, {"ticker": "AVGO"}], {"AMD": "Semi", "NVDA": "Semi", "AVGO": "Semi"}, 2)
    assert o["breach"] and o["open_in_sector"] == ["NVDA", "AVGO"]


# ---------- Agent 5 journal
def test_journal_append_only_chain_and_process_vs_pnl(tmp_path):
    j = tmp_path / "j.jsonl"
    t = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
    A.journal_log(j, mode="swing", ticker="nvda", decision="TAKEN", rules_followed=True, bear_case=["a", "b", "c"], now=t)
    A.journal_log(j, mode="day", ticker="XYZ", decision="SKIPPED", rules_followed=False, broken_rules=["chased entry"], now=t)
    A.journal_log(j, mode="swing", ticker="NVDA", decision="CLOSED", rules_followed=True, pnl_usd=-120.0, r_multiple=-0.3, now=t)
    rows = A.journal_read(j)
    assert [r["seq"] for r in rows] == [1, 2, 3] and rows[0]["ticker"] == "NVDA"
    s = A.journal_summary(rows)
    assert s["rule_following_rate"] == 0.5 and s["pnl_usd_total"] == -120.0 and s["broken_rules"] == {"chased entry": 1}
    assert A.open_swings(rows) == []
    lines = j.read_text().splitlines()
    tampered = json.loads(lines[1])
    tampered["process"]["rules_followed"] = True
    j.write_text("\n".join([lines[0], json.dumps(tampered, sort_keys=True), lines[2]]) + "\n")
    with pytest.raises(ValueError, match="chain broken"):
        A.journal_read(j)


def test_journal_refuses_bad_entries(tmp_path):
    j = tmp_path / "j.jsonl"
    with pytest.raises(ValueError, match="three"):
        A.journal_log(j, mode="day", ticker="X", decision="TAKEN", rules_followed=True, bear_case=["a"])
    with pytest.raises(ValueError, match="name the broken"):
        A.journal_log(j, mode="day", ticker="X", decision="SKIPPED", rules_followed=False)
    with pytest.raises(ValueError, match="CLOSED"):
        A.journal_log(j, mode="day", ticker="X", decision="SKIPPED", rules_followed=True, pnl_usd=10)
    assert not j.exists()


def test_module_is_offline():
    src = (ROOT / "src/desk/five_agent.py").read_text() + (ROOT / "scripts/arca_desk.py").read_text()
    for lib in ("requests", "urllib", "http.client", "socket", "aiohttp", "databento", "protected"):
        assert f"import {lib}" not in src and f"from {lib}" not in src
