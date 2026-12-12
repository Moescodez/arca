"""Synthetic tests for replay_session_anchor_v1 and G1-G6. No real data."""

import numpy as np
import pandas as pd

from src.backtest.gold import session_engine as se, session_hypotheses as hy

ET = "America/New_York"


def build(sessions, price=3000.0, wiggle=0.5, edit=None, drop=()):
    rows = []
    for s in sessions:
        a, b = se.at(s, "18:00", ET, -1), se.at(s, "17:00", ET)
        for k, ts in enumerate(range(a, b, se.MIN)):
            if ts in drop:
                continue
            p = price + (wiggle if k % 2 else -wiggle)
            rows.append({"ts_ns": ts, "session": s, "contract": "MGCJ5", "open": p, "high": p + 0.2, "low": p - 0.2, "close": p, "volume": 500.0})
    frame = pd.DataFrame(rows)
    if edit:
        edit(frame)
    table = pd.DataFrame({"session": sessions})
    return se.Market(frame, table)


DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-02-03", periods=24)]


def test_london_clock_handles_dst_mismatch():
    assert pd.Timestamp(se.at("2025-03-12", "08:00", "Europe/London"), tz="UTC").tz_convert(ET).hour == 4  # US on DST, UK not yet
    assert pd.Timestamp(se.at("2025-04-02", "08:00", "Europe/London"), tz="UTC").tz_convert(ET).hour == 3


def test_gap_rule_allows_five_missing_minutes_not_six():
    s = DAYS[-1]
    a = se.at(s, "08:20", ET)
    m5 = build([s], drop={a + i * se.MIN for i in range(1, 6)})
    m6 = build([s], drop={a + i * se.MIN for i in range(1, 7)})
    assert m5.coverage_ok(s, a, se.at(s, "16:00", ET))        # 455 of 460 present, longest gap 5
    assert not m6.coverage_ok(s, a, se.at(s, "16:00", ET))    # longest gap 6


class Fixed:
    ID = "TEST"

    def __init__(self, sig):
        self.sig = sig

    def signal(self, m, s):
        return ("SIGNAL", self.sig) if s == DAYS[-1] else ("NO_SIGNAL", None)


def test_stop_taken_first_when_one_minute_touches_both():
    s = DAYS[-1]
    t = se.at(s, "09:00", ET)

    def edit(f):
        i = f.index[f.ts_ns == t + se.MIN][0]
        f.loc[i, ["high", "low"]] = [3020.0, 2990.0]
    m = build(DAYS, edit=edit)
    sig = se.Signal(1, t, 3000.6, 2995.0, lambda e, st: 3010.0, se.at(s, "11:00", ET), 1000.0)
    eng = se.SessionEngine(m, Fixed(sig), DAYS[20:], fee=1.92).run()
    assert eng.trades[0]["exit_reason"] == "STOP" and eng.trades[0]["exit"] == 2994.9


def test_risk_cap_skips_and_never_resizes_below_one():
    s = DAYS[-1]
    m = build(DAYS)
    sig = se.Signal(1, se.at(s, "09:00", ET), 3000.6, 2970.0, lambda e, st: 3100.0, se.at(s, "11:00", ET), 1000.0)
    eng = se.SessionEngine(m, Fixed(sig), DAYS[20:], fee=1.92).run()
    assert not eng.trades and eng.decisions[-1]["reason"] == "RISK_OR_LIQUIDITY_CAP"


def test_forced_flat_at_1655_and_fee_arithmetic():
    s = DAYS[-1]
    m = build(DAYS, wiggle=0.0)
    sig = se.Signal(1, se.at(s, "15:00", ET), 3000.1, 2995.0, lambda e, st: 3050.0, se.at(s, "17:00", ET), 1000.0)
    t = se.SessionEngine(m, Fixed(sig), DAYS[20:], fee=1.92).run().trades[0]
    assert t["exit_reason"] == "FLAT_1655" and t["exit_time"].startswith(f"{s}T16:54")
    assert abs(t["net_pnl"] - (t["exit"] - t["entry"]) * 10 * t["quantity"] + 1.92 * t["quantity"]) < 1e-9


def test_g1_breakout_trades_long_with_mid_stop():
    s = DAYS[-1]
    lon = se.at(s, "08:10", "Europe/London")

    def edit(f):
        for d in DAYS[:-1]:  # a wide minute each prior session, so ATR20 is large and the Asia filter passes
            i = f.index[(f.session == d) & (f.ts_ns == se.at(d, "12:00", ET))][0]
            f.loc[i, ["high", "low"]] = [3030.0, 2970.0]
        sel = (f.session == s) & (f.ts_ns >= lon) & (f.ts_ns < lon + 5 * se.MIN)
        f.loc[sel, ["open", "close"]] = 3003.0
        f.loc[sel, "high"] = 3003.2
        f.loc[sel, "low"] = 3002.8
        after = (f.session == s) & (f.ts_ns >= lon + 5 * se.MIN)
        f.loc[after, ["open", "close"]] = 3003.0
        f.loc[after, "high"] = 3003.2
        f.loc[after, "low"] = 3002.8
    m = build(DAYS, edit=edit)
    reason, sig = hy.G1.signal(m, s)
    assert reason == "SIGNAL" and sig.direction == 1
    eng = se.SessionEngine(m, hy.G1, DAYS[20:], fee=1.92).run()
    t = eng.trades[0]
    assert t["initial_stop"] == 3000.0 and t["exit_reason"] in {"TIME_EXIT", "TARGET", "STOP"}
    assert t["entry"] == 3003.1


def test_every_hypothesis_runs_on_synthetic_market():
    rng = np.random.default_rng(3)

    def edit(f):
        steps = rng.choice([-0.3, -0.1, 0.1, 0.3], size=len(f)).cumsum()
        f["open"] = (3000 + steps).round(1)
        f["close"] = (f["open"] + rng.choice([-0.2, 0.0, 0.2], size=len(f))).round(1)
        f["high"] = f[["open", "close"]].max(axis=1) + 0.1
        f["low"] = f[["open", "close"]].min(axis=1) - 0.1
    m = build(DAYS, edit=edit)
    for h in hy.ALL.values():
        eng = se.SessionEngine(m, h, DAYS[20:], fee=1.92).run()
        assert len(eng.decisions) == 4
        for t in eng.trades:
            assert abs(t["entry"] * 10 - round(t["entry"] * 10)) < 1e-6 and t["planned_risk_usd"] <= 250 + 1e-6
