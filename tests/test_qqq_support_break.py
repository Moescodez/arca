"""QQQ-SUPPORT-BREAK: synthetic data only."""
import random

import numpy as np
import pytest

from src.research import qqq_support_break as S


def bars_from(rows, sess=lambda i: "S", date=lambda i: "2026-03-02"):
    return [{"session": sess(i), "date": date(i), "minute": 570 + 5 * i, "end_utc": (i + 1) * 300_000,
             "open": o, "high": h, "low": l, "close": c, "volume": 100} for i, (o, h, l, c) in enumerate(rows)]


def test_intraday_levels_are_causal():
    rows = [(100, 101, 99, 100)] * 78 + [(100, 100.5, 99.5, 100)] * 10
    b = bars_from(rows, sess=lambda i: "A" if i < 78 else "B")
    lv = S.level_schedule("INTRA", b, [], [])
    assert lv[0] == []                                                         # first session: no prior low
    assert ("PREV_SESSION_LOW", 99) in lv[78] and not any(n == "OPENING_RANGE_LOW" for n, _ in lv[79])
    assert ("OPENING_RANGE_LOW", 99.5) in lv[81]


def test_touch_break_follow_retest_and_entries():
    a = 1.0
    rows = [(105, 105.5, 104.5, 105)] * 20                                     # warm ATR ~1
    rows += [(105, 105, 100.05, 100.5)]                                        # touch L=100 (low within 0.1 ATR)
    rows += [(100.5, 100.6, 99.4, 99.6)]                                       # break close <= 99.75
    rows += [(99.6, 99.95, 99.5, 99.7)]                                        # retest high >= 99.9
    rows += [(99.7, 99.8, 99.3, 99.4)]                                         # close < 99.9 -> E2 signal
    rows += [(99.4, 99.5, 97.5, 97.8)] + [(97.8, 98, 97.6, 97.8)] * 5         # reaches next support 98
    b = bars_from(rows)
    lv = [[("TEST", 100.0), ("NEXT", 98.0)] for _ in b]
    atr = [a] * len(b)
    ev = S.touches("INTRA", b, lv, atr)
    e = [x for x in ev if x["level"] == "TEST"][0]
    assert e["break"] == "BREAK" and e["touch_to_break_bars"] == 1 and e["next_support"] == 98.0 and not e["next_synthetic"]
    assert e["follow"] == "REACHED" and e["break_to_next_bars"] == 3 and e["retest"] and e["e2_signal_index"] == 22   # the retest bar itself closes back below: rejection
    t1 = S.entry_trade("INTRA", b, e["break_index"], 100.0, a, 98.0)
    assert t1["entry"] == 99.6 and t1["reason"] == "TARGET" and t1["exit"] == 98.0
    assert t1["net_R"] == pytest.approx(((99.6 - 98.0) - 0.02) / (100.5 - 99.6))


def test_reject_rearms_and_synthetic_next():
    rows = [(105, 105.5, 104.5, 105)] * 20 + [(105, 105, 100.05, 100.5), (100.5, 101.6, 100.4, 101.5)] + [(101.5, 101.6, 101.4, 101.5)] * 30
    b = bars_from(rows)
    ev = S.touches("INTRA", b, [[("TEST", 100.0)] for _ in b], [1.0] * len(b))
    assert ev[0]["break"] == "REJECT" and ev[0]["next_synthetic"] and ev[0]["next_support"] == pytest.approx(98.0)


def test_vix_state_and_features():
    vix = [{"date": f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}", "close": 15 + (i % 10)} for i in range(300)]
    st = S.vix_state(vix, vix[290]["date"])
    assert st["VIX_HIGH"] == (vix[289]["close"] > sorted(v["close"] for v in vix[37:289])[int(0.7 * 252)])
    assert S.vix_state(vix, vix[100]["date"]) == {"VIX_HIGH": None, "VIX_UP": None}


def test_logistic_and_auc():
    rng = np.random.default_rng(1)
    X = rng.integers(0, 2, (2000, 3)).astype(float)
    p = 1 / (1 + np.exp(-(-1 + 2 * X[:, 0])))
    y = (rng.random(2000) < p).astype(float)
    w = S.logistic_fit(X, y)
    assert w[1] > 1.5 and abs(w[2]) < 0.3
    assert S.auc(y, S.predict(w, X)) > 0.65
    assert S.auc(np.array([1, 0, 1, 0.]), np.array([.9, .1, .8, .2])) == 1.0
    assert S.two_prop_p(30, 50, 15, 50) < 0.01 and S.two_prop_p(3, 5, 1, 5) is None
