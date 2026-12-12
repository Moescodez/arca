"""QQQ-INDICATORS-MTF (phase 2): synthetic data only; hand-calculated indicator values."""
import math
import random

import numpy as np
import pytest

from src.research import qqq_indicators_mtf as I
from src.research import qqq_patterns_mtf as Q


def bars_from(rows, session_of=lambda i: "S", date="2026-03-02"):
    return [{"session": session_of(i), "date": date, "minute": 570 + 5 * i, "end_utc": (i + 1) * 300_000,
             "open": o, "high": h, "low": l, "close": c, "volume": v} for i, (o, h, l, c, v) in enumerate(rows)]


def test_sma_ema_rsi_hand_values():
    x = [1, 2, 3, 4, 5, 6]
    assert I.sma(x, 3) == [None, None, 2, 3, 4, 5]
    e = I.ema(x, 3)
    assert e[:2] == [None, None] and e[2] == 2 and e[3] == pytest.approx(0.5 * 4 + 0.5 * 2) and e[4] == pytest.approx(0.5 * 5 + 0.5 * 3)
    c = [44, 44.34, 44.09, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00]
    r = I.rsi(c, 14)
    ch = [b - a for a, b in zip(c[:-1], c[1:])]
    up = sum(max(v, 0) for v in ch[:14]) / 14; dn = sum(max(-v, 0) for v in ch[:14]) / 14
    assert r[14] == pytest.approx(100 - 100 / (1 + up / dn))
    up2, dn2 = (up * 13 + max(ch[14], 0)) / 14, (dn * 13 + max(-ch[14], 0)) / 14
    assert r[15] == pytest.approx(100 - 100 / (1 + up2 / dn2)) and r[13] is None


def test_vwap_bands_reset_by_session():
    b = bars_from([(10, 11, 9, 10, 100), (10, 13, 11, 12, 300), (20, 21, 19, 20, 50)], session_of=lambda i: "A" if i < 2 else "B")
    vw, up, lo = I.vwap_bands(b)
    tp1, tp2 = 10.0, 12.0
    m = (tp1 * 100 + tp2 * 300) / 400
    sd = math.sqrt((tp1 * tp1 * 100 + tp2 * tp2 * 300) / 400 - m * m)
    assert vw[1] == pytest.approx(m) and up[1] == pytest.approx(m + sd) and lo[1] == pytest.approx(m - sd)
    assert vw[2] == pytest.approx(20.0) and up[2] == pytest.approx(20.0)                      # new session restarts


def test_divergence_tradingview_logic():
    # RSI pivot lows at 10 and 30 (higher), price lows at 10 and 30 (lower) -> bullish signal at 35.
    n = 50
    osc = [50.0] * n
    for k in range(5, 16):
        osc[k] = 50 - (5 - abs(k - 10)) * 4            # pivot low 30 at 10
    for k in range(25, 36):
        osc[k] = 50 - (5 - abs(k - 30)) * 2            # pivot low 40 at 30 (higher)
    rows = []
    for k in range(n):
        lowp = 100 - (1 if k == 10 else 0) - (2 if k == 30 else 0)
        rows.append((100, 101, lowp, 100, 10))
    b = bars_from(rows)
    div = I.divergences(b, osc)
    assert div == {35: 1}
    osc2 = list(osc); osc2[30] = 25                       # RSI lower low too -> no regular bullish divergence
    for k in range(25, 36):
        osc2[k] = min(osc2[k], 50 - (5 - abs(k - 30)) * 5)
    assert 35 not in I.divergences(b, osc2)


def test_vectorized_simulation_equals_phase1():
    rng = random.Random(4)
    rows, p = [], 100.0
    for i in range(400):
        o = p; p = round(p + rng.uniform(-0.5, 0.5), 2)
        rows.append((o, max(o, p) + rng.uniform(0, 0.3), min(o, p) - rng.uniform(0, 0.3), p, 100))
    b = bars_from(rows, session_of=lambda i: f"S{i // 78}")
    S = I.Series(b, "5m")
    for _ in range(200):
        s = rng.randrange(20, 390)
        d = rng.choice((1, -1))
        res = S.bracket(np.array([s]), np.array([d]))
        if not len(res["e"]):
            assert b[s + 1]["session"] != b[s]["session"]
            continue
        e = int(res["e"][0]); a = S.atr[s]; ent = b[e]["open"]
        ref = Q.simulate(b, e, d, ent - d * a, ent + 2 * d * a, 24, True)
        assert res["exit"][0] == pytest.approx(ref["exit"]) and ("TIME", "STOP", "TARGET")[res["why"][0]] == ref["reason"]
        assert res["net"][0] == pytest.approx(((ref["exit"] - ent) * d - 0.02) / a)


def test_signals_and_overlap():
    rows = [(10, 10.1, 9.9, 10, 100)] * 30 + [(10, 12, 9.9, 11.5, 5000)] + [(11.5, 11.6, 11.4, 11.5, 100)] * 40
    b = bars_from(rows)
    ind = I.indicators(b)
    sig = I.signals(b, ind, "5m")
    assert 30 in sig[("SMA20_CROSS", 1)] and 30 in sig[("VOLUME_SPIKE", 1)] and 30 in sig[("VWAP_CROSS", 1)]
    S = I.Series(b, "5m")
    tr = I.run_rule(S, [30, 31, 32], 1, seed=1)
    assert tr[0]["status"] == "TRADE" and all(t["status"] == "SKIPPED_OVERLAP" for t in tr[1:])


def test_conditions_at():
    rows = [(10 + i * 0.01, 10.1 + i * 0.01, 9.9 + i * 0.01, 10 + i * 0.01, 100) for i in range(250)]
    b = bars_from(rows)
    ind = I.indicators(b)
    c = I.conditions_at(ind, b, 240, 1, "5m")
    assert c["SMA20_ALIGNED"] and c["EMA200_ALIGNED"] and c["VWAP_SIDE_ALIGNED"]
    assert I.conditions_at(ind, b, 240, -1, "1D")["SMA20_ALIGNED"] is False and "VWAP_SIDE_ALIGNED" not in I.conditions_at(ind, b, 240, -1, "1D")
