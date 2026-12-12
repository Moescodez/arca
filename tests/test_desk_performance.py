from datetime import datetime, timezone

import pytest

from src.desk import journal as J, performance as P

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
CALL = {"occ_symbol": "TQQQ261204C00080000"}


def trade(path, mode, entry_px, exit_px=None, qty=1, src="PAPER_ASSUMED", tag="pdh_break", when="2026-11-24T15:05:00Z"):
    p = J.plan(mode=mode, underlying="TQQQ", structure="long_call", contract=CALL, quantity=qty, limit_price=entry_px,
               quote={"source": "MANUAL_OBSERVATION", "quote_time": NOW.isoformat(), "bid": entry_px - 0.01, "ask": entry_px},
               setup_tags=[tag], thesis="t", now=NOW, path=path)
    if p["event_type"] != "PLAN":
        return p, None
    e = J.entry(p["trade_id"], quantity=qty, avg_price=entry_px, fill_time=when, source=src, path=path)
    if exit_px is not None:
        J.exit(p["trade_id"], quantity=qty, avg_price=exit_px, fill_time="2026-11-24T19:00:00Z", source=src, reason="target", path=path)
    return p, e


@pytest.fixture
def jpath(tmp_path):
    return tmp_path / "desk_journal.jsonl"


def test_closed_trade_pnl_r_and_summary(jpath):
    trade(jpath, "PAPER", 0.40, 0.60)                    # +20.00 - fees 0.04 buy, 0.04 + SEC 0.01 sell = +19.91
    p2, e2 = trade(jpath, "PAPER", 0.40, 0.20, tag="vwap_reclaim", when="2026-11-24T18:00:00Z")   # -20.09
    trade(jpath, "PAPER", 0.30)                          # open: excluded
    trade(jpath, "LIVE", 0.04, 0.05, src="BROKER_CONFIRMATION")   # live: never in the paper report
    rows = J.read(jpath)
    closed = P.closed_trades(rows, "PAPER")
    assert [t["pnl_usd"] for t in closed] == [19.91, -20.09]
    assert closed[0]["r"] == pytest.approx(19.91 / 40.09, abs=1e-4)
    rep = P.report(rows, "PAPER")["overall"]
    assert rep["closed_trades"] == 2 and rep["win_rate"] == 0.5 and rep["expectancy_usd"] == -0.09
    assert rep["profit_factor"] == pytest.approx(0.991, abs=1e-3) and rep["max_drawdown_usd"] == 20.09
    assert rep["longest_losing_streak"] == 1 and "descriptive only" in rep["warning"]
    assert set(P.report(rows, "PAPER")["by_session"]) == {"open (09:30-10:30)", "midday (10:30-14:00)"}   # 18:00Z = 13:00 ET
    live = P.report(rows, "LIVE")["overall"]
    assert live["closed_trades"] == 1 and live["net_pnl_usd"] == pytest.approx(1.0 - 0.04 - 0.05, abs=1e-9)


def test_corrections_applied_before_figures(jpath):
    p, e = trade(jpath, "PAPER", 0.40)
    x = J.exit(p["trade_id"], quantity=1, avg_price=0.20, fill_time="2026-11-24T19:00:00Z", source="PAPER_ASSUMED",
               reason="stop", path=jpath)
    J.correction(p["trade_id"], target_event_id=x["event_id"], field="avg_price", new_value=0.25, reason="typo", path=jpath)
    assert P.closed_trades(J.read(jpath), "PAPER")[0]["pnl_usd"] == -15.09


def test_rejected_plans_and_unknown_mode_excluded(jpath):
    trade(jpath, "LIVE", 0.50, 0.60, src="BROKER_CONFIRMATION")     # rejected at $5 live
    assert P.report(J.read(jpath), "LIVE")["overall"] == {"closed_trades": 0}
    with pytest.raises(ValueError):
        P.closed_trades([], "BOTH")


def test_live_today_counts_only_todays_live_trades_and_losses(jpath):
    trade(jpath, "LIVE", 0.04, 0.01, src="BROKER_CONFIRMATION")                       # -3.09 today
    trade(jpath, "LIVE", 0.04, 0.05, src="BROKER_CONFIRMATION")                       # +0.91 today
    trade(jpath, "PAPER", 0.40, 0.10)                                                 # paper never counts
    t = P.live_today(J.read(jpath), now=NOW)
    assert t["date_et"] == "2026-11-24" and t["trades_today"] == 2
    assert t["net_pnl_closed_today_usd"] == pytest.approx(-2.18) and t["realised_loss_usd"] == pytest.approx(2.18)
    assert P.live_today(J.read(jpath), now=datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc))["trades_today"] == 0


def test_bootstrap_interval_from_ten_trades(jpath):
    for i in range(10):
        trade(jpath, "PAPER", 0.40, 0.60 if i % 2 else 0.25)
    rep = P.report(J.read(jpath), "PAPER")["overall"]
    lo, hi = rep["expectancy_usd_95ci_bootstrap"]
    assert lo <= rep["expectancy_usd"] <= hi


def test_mfe_mae_mistakes_and_conviction_in_report(jpath):
    p1 = J.plan(mode="PAPER", underlying="TQQQ", structure="long_call", contract=CALL, quantity=1, limit_price=0.40,
                quote={"source": "MANUAL_OBSERVATION", "quote_time": NOW.isoformat(), "bid": 0.39, "ask": 0.40},
                conviction=3, now=NOW, path=jpath)
    J.entry(p1["trade_id"], quantity=1, avg_price=0.40, fill_time="2026-11-24T15:05:00Z", source="PAPER_ASSUMED", path=jpath)
    J.exit(p1["trade_id"], quantity=1, avg_price=0.30, fill_time="2026-11-24T19:00:00Z", source="PAPER_ASSUMED", reason="stop", path=jpath)
    J.review(p1["trade_id"], mfe_premium=0.60, mae_premium=0.25, mistake_tags=["late_exit"], path=jpath)
    trade(jpath, "PAPER", 0.40, 0.60)                                   # conviction not recorded, not reviewed
    rows = J.read(jpath)
    t = next(x for x in P.closed_trades(rows, "PAPER") if x["trade_id"] == p1["trade_id"])
    assert t["mfe_usd"] == 20.0 and t["mae_usd"] == -15.0 and t["mfe_r"] == pytest.approx(20 / 40.09, abs=1e-4)
    rep = P.report(rows, "PAPER")
    o = rep["overall"]
    assert o["reviewed_trades"] == 1 and o["average_mfe_r"] == pytest.approx(0.4989, abs=1e-3)
    assert o["mistakes"]["trades_with_mistakes"] == 1 and o["mistakes"]["net_pnl_with_mistakes_usd"] == -10.09
    assert set(rep["by_conviction"]) == {"3", "not recorded"} and "Descriptive" in rep["by_conviction_note"]
    assert rep["by_mistake_tag"]["late_exit"] == {"trades": 1, "net_pnl_usd": -10.09}
