"""ARCA OPTIONS scan and journal: rules, the quote gate on realistic missing data, executable pricing, journal chain."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.research import arca_options_brief as B
from src.research import arca_options_scan as S

OPEN = datetime(2026, 11, 16, 15, 0, tzinfo=timezone.utc)     # Monday 10:00 ET
CLOSED = datetime(2026, 11, 14, 15, 0, tzinfo=timezone.utc)   # Saturday


def series(start, step, n=260, wiggle=0.004, seed=1):
    rng = np.random.default_rng(seed)
    values = start * np.cumprod(1 + step + rng.normal(0, wiggle, n))
    return pd.Series(values, index=pd.bdate_range("2025-10-01", periods=n))


def contract(strike, right, dte, bid, ask, oi=500, now=OPEN, iv=0.22, timed=False, **k):
    exp = (now.date() + timedelta(days=dte)).isoformat()
    c = {"contract_symbol": f"X{exp}{right[0].upper()}{strike}", "option_type": right, "strike": float(strike), "expiration": exp,
         "days_to_expiration": dte, "bid": bid, "ask": ask, "open_interest": oi, "volume": 10, "implied_volatility": iv,
         "source": "broker-test" if timed else "yfinance", "fetched_at": now.isoformat(), "last_trade_time": now.isoformat(),
         "quote_time": now.isoformat() if timed else None, "feed_delay_seconds": 0 if timed else None, "quote_flags": []}
    c.update(k)
    return c


def chain_for(spot, now=OPEN, bad=None, timed=True):
    rows = []
    for dte in (30, 121, 300):
        for k in range(int(spot * 0.8) // 5 * 5, int(spot * 1.25), 5):
            intrinsic = max(spot - k, 0)
            mid = intrinsic + spot * 0.04 * (dte / 120) ** 0.5
            rows.append(contract(k, "call", dte, round(mid - 0.05, 2), round(mid + 0.05, 2), now=now, timed=timed))
    if bad:
        for r in rows:
            r.update(bad)
    return {"provider_status": "OK", "source": "yfinance", "source_timestamp": now.isoformat(), "contract_count": len(rows), "contracts": rows}


def scan(histories, chain=None, now=OPEN):
    return S.run_scan(list(histories), now=now, history_fn=lambda t: histories[t], rate_fn=lambda: (0.04, "test"),
                      earnings_fn=lambda t: None, chain_fn=lambda t, **k: chain if chain is not None else chain_for(float(histories[t].iloc[-1]), now))


def test_direction_rules():
    spy = series(500, 0.0002)
    up, down = series(100, 0.003), series(100, -0.003, seed=2)
    flat = pd.concat([series(100, 0.002, n=245), series(150, -0.01, n=15, seed=4)]).reset_index(drop=True)
    flat.index = pd.bdate_range("2025-10-01", periods=len(flat))  # uptrend, then a drop below the 50-day: mixed
    assert S.direction(S.underlying_context("UP", up, spy))["direction"] == "bullish"
    assert S.direction(S.underlying_context("DN", down, spy))["direction"] == "bearish"
    assert S.direction(S.underlying_context("FL", flat, spy))["direction"] is None
    assert S.direction(S.underlying_context("SHORT", up.iloc[:100], spy))["reason"].startswith("only 100 daily closes")
    assert "returned no daily closes" in S.direction(S.underlying_context("EMPTY", up.iloc[:0], spy))["reason"]
    ext = S.direction({"close": 120, "sma50": 110, "sma200": 100, "rs_3m_vs_spy_pct": 5, "rsi14": 80})
    assert ext["direction"] == "bullish" and ext["wait"]


def test_live_scan_qualifies_only_clean_priced_contracts():
    spy, up = series(500, 0.0002), series(100, 0.0015)
    result = scan({"SPY": spy, "UP": up})
    ideas = result["tickers"]["UP"]["ideas"]
    assert result["mode"] == "LIVE"
    swing = ideas["swing"]
    assert swing["days_to_expiration"] == 121 and swing["right"] == "call"
    assert swing["verdict"] in ("QUALIFIED", "WAIT"), swing["reasons"]
    p = swing["pricing"]
    assert p["natural_debit"] == pytest.approx(swing["long"]["ask"] - swing["short"]["bid"])
    assert p["max_loss_usd"] == pytest.approx(p["natural_debit"] * 100) and p["breakeven"] == pytest.approx(swing["long"]["strike"] + p["natural_debit"])
    assert swing["model_greeks"]["long"]["source"].startswith("black_scholes")
    assert all(q["note"].startswith("payoff ratio") for q in result["qualified_ranked"])


@pytest.mark.parametrize("bad, text", [
    ({"bid": None}, "missing bid"), ({"bid": float("nan")}, "one-sided"), ({"bid": 0.0}, "one-sided"),
    ({"open_interest": None}, "open interest not provided"), ({"open_interest": 3}, "below"),
    ({"fetched_at": None, "source_timestamp": None}, "missing fetched_at"),
])
def test_missing_or_bad_quote_data_is_rejected_not_repaired(bad, text):
    spy, up = series(500, 0.0002), series(100, 0.0015)
    swing = scan({"SPY": spy, "UP": up}, chain=chain_for(float(up.iloc[-1]), bad=bad))["tickers"]["UP"]["ideas"]["swing"]
    assert swing["verdict"] == "REJECTED"
    assert any(text in r for r in swing["reasons"]), swing["reasons"]


def test_crossed_and_wide_quotes_and_thin_payoff_rejected():
    spy, up = series(500, 0.0002), series(100, 0.0015)
    spot = float(up.iloc[-1])
    crossed = chain_for(spot)
    for r in crossed["contracts"]:
        r["bid"], r["ask"] = r["ask"] + 0.1, r["ask"]
    assert scan({"SPY": spy, "UP": up}, chain=crossed)["tickers"]["UP"]["ideas"]["swing"]["verdict"] == "REJECTED"
    wide = chain_for(spot)
    for r in wide["contracts"]:
        r["bid"], r["ask"] = r["bid"] * 0.5, r["ask"] * 1.5
    reasons = scan({"SPY": spy, "UP": up}, chain=wide)["tickers"]["UP"]["ideas"]["swing"]["reasons"]
    assert any("spread" in r for r in reasons)
    thin = B.price_vertical({"strike": 190, "bid": 8.4, "ask": 8.6}, {"strike": 200, "bid": 1.5, "ask": 1.6}, "call")
    assert thin["debit_pct_of_width"] == 71.0  # would be rejected by the 60% rule


def test_market_closed_scan_never_qualifies_and_cannot_journal(tmp_path):
    spy, up = series(500, 0.0002), series(100, 0.0015)
    result = scan({"SPY": spy, "UP": up}, chain=chain_for(float(up.iloc[-1]), now=CLOSED), now=CLOSED)
    assert result["mode"].startswith("PREPARATORY") and result["qualified_ranked"] == []
    assert "QUALIFIED" not in result["verdict_counts"]
    with pytest.raises(ValueError, match="live-session"):
        S.journal_qualified(result, path=tmp_path / "j.jsonl")


def test_provider_failure_and_missing_iv_are_reported():
    spy, up = series(500, 0.0002), series(100, 0.0015)
    failed = {"provider_status": "NOT_AVAILABLE", "contracts": [], "message": "CONNECT tunnel failed"}
    ideas = scan({"SPY": spy, "UP": up}, chain=failed)["tickers"]["UP"]["ideas"]
    assert {i["verdict"] for i in ideas.values()} == {"NO_CHAIN"} and "tunnel" in ideas["swing"]["reasons"][0]
    no_iv = chain_for(float(up.iloc[-1]), bad={"implied_volatility": None})
    swing = scan({"SPY": spy, "UP": up}, chain=no_iv)["tickers"]["UP"]["ideas"]["swing"]
    assert swing["model_greeks"]["long"] is None  # no IV, no invented Greeks


def test_history_failure_is_reported_not_filled():
    def broken(t):
        if t == "BAD":
            raise RuntimeError("HTTP 404")
        return series(500, 0.0002)
    result = S.run_scan(["SPY", "BAD"], now=OPEN, history_fn=broken, rate_fn=lambda: (0.04, "t"), earnings_fn=lambda t: None,
                        chain_fn=lambda t, **k: {"contracts": []})
    assert "history unavailable" in result["tickers"]["BAD"]["direction"]["reason"]


def test_journal_chain_reuses_journal_scoring_verifier_and_exit_rules(tmp_path):
    spy, up = series(500, 0.0002), series(100, 0.0015)
    result = scan({"SPY": spy, "UP": up})
    for row in result["tickers"].values():
        for i in row["ideas"].values():
            i["verdict"] = "QUALIFIED" if i.get("pricing", {}).get("status") == "PRICED" else i["verdict"]
    path = tmp_path / "ideas.jsonl"
    written = S.journal_qualified(result, path=path)
    S.journal_published({"ticker": "NVDA", "published_at": "2026-11-13T21:32:07+00:00", "verdict": "NO_TRADE", "reason": "test"}, path=path)
    assert written and S.verify_journal(path)["status"] == "ok"
    row = written[0]
    debit, width = row["entry"]["natural_debit"], row["idea"]["pricing"]["width"]
    assert row["target"]["exit_value_at_or_above"] == pytest.approx(0.75 * width)
    today = date.fromisoformat(row["published_at"][:10])
    assert S.exit_decision(row, exit_value=0.8 * width, underlying_close=row["underlying_price"], today=today) == "target"
    assert S.exit_decision(row, exit_value=debit, underlying_close=row["invalidation"]["level"] - 1, today=today) == "invalidation"
    late = date.fromisoformat(row["idea"]["expiration"]) - timedelta(days=21)
    assert S.exit_decision(row, exit_value=debit, underlying_close=row["underlying_price"], today=late) == "time"
    assert S.outcome(row, debit * 1.5)["r_multiple"] == pytest.approx(0.5)
    lines = path.read_text().splitlines(keepends=True)
    lines[0] = lines[0].replace('"ticker": "UP"', '"ticker": "XX"', 1)  # newest row is sealed only by the next append
    path.write_text("".join(lines))
    assert S.verify_journal(path)["status"] == "broken"


def test_untimed_yahoo_quotes_in_session_are_conditional_never_qualified(tmp_path):
    spy, up = series(500, 0.0002), series(100, 0.0015)
    result = scan({"SPY": spy, "UP": up}, chain=chain_for(float(up.iloc[-1]), timed=False))
    swing = result["tickers"]["UP"]["ideas"]["swing"]
    assert result["mode"] == "LIVE" and swing["verdict"] == "CONDITIONAL"
    assert any("broker-side quote" in r for r in swing["reasons"])
    assert result["qualified_ranked"] == []
    path = tmp_path / "ideas.jsonl"
    S.journal_published({"ticker": "XLV", "published_at": "2026-11-13T21:32:07+00:00", "verdict": "UNDERLYING_ONLY", "reason": "friday"}, path=path)
    S.journal_published({"ticker": "NVDA", "published_at": "2026-11-13T21:32:07+00:00", "verdict": "NO_TRADE", "reason": "friday"}, path=path)
    written = S.journal_qualified(result, path=path)
    assert written and {w["kind"] for w in written} == {"CONDITIONAL"} and not any(w["counts_as_verified_prediction"] for w in written)
    assert S.verified_predictions(path) == []  # neither Friday's published ideas nor conditional ones count
    assert S.verify_journal(path)["status"] == "ok"
