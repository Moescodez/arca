"""Self-checks of the frozen TREND-PORTFOLIO v1 engine on synthetic prices only (added 2026-12-01 after the discovery run,
before the confirmation export). Not pinned in SPEC_v1.json and changes no frozen file.

1. Look-ahead guard: cutting the data at a random point never changes any marker or signal dated before the cut.
2. Planted edge: persistent trends must be found (high Sharpe, beats random-sign twins).
3. Pure noise: a driftless random walk must show no edge (Sharpe near zero, not better than twins).
"""
import random

from src.research import trend_portfolio as T

SYMS = ("CL1!", "ZN1!", "GC1!", "ZC1!", "6E1!", "HG1!", "ZB1!", "SI1!")


def _daily(n_months, rng, drift_fn, vol=1.0, start=(1980, 1), roll_every=3):
    out, y, m, a, off = [], start[0], start[1], 1000.0, 5.0
    for k in range(n_months):
        for d in range(1, 22):
            a += drift_fn(k) + rng.gauss(0, vol)
            if d == 15 and k % roll_every == 0:
                off += rng.uniform(-2, 2)
            out.append((y * 10000 + m * 100 + d, a, a + off))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _data(n_months, seed, drift):
    rng = random.Random(seed)
    data = {}
    for i, s in enumerate(SYMS):
        phase = rng.randrange(36)
        fn = (lambda k, p=phase: (0.35 if ((k + p) // 36) % 2 == 0 else -0.35)) if drift else (lambda k: 0.0)
        data[s] = {r["ym"]: r for r in T.monthly_from_daily(_daily(n_months, rng, fn))}
    return data


def test_lookahead_guard_markers_and_signals_unchanged_by_truncation():
    rng = random.Random(7)
    days = _daily(48, rng, lambda k: 0.1)
    full = {r["ym"]: r for r in T.monthly_from_daily(days)}
    for _ in range(30):
        cut = rng.randrange(300, len(days))
        part = {r["ym"]: r for r in T.monthly_from_daily(days[:cut])}
        assert part and all(full[ym] == rec for ym, rec in part.items())
    data = _data(60, 3, drift=False)
    months = T._months(198101, 198412)
    sig_full = T.signals(data, months)
    for c in rng.sample(months, 15):
        trunc = {s: {ym: r for ym, r in d.items() if ym <= c} for s, d in data.items()}
        sig_cut = T.signals(trunc, [m for m in months if m <= c])
        for t in T.TRIALS:
            assert all(sig_cut[t][ym] == sig_full[t][ym] for ym in sig_cut[t])


def test_planted_trend_edge_is_found():
    data = _data(300, 11, drift=True)
    res = T.evaluate(data, 198201, 200312, n_twins=60)
    for t in T.TRIALS:
        r = res["trials"][t]
        assert r["net"]["sharpe"] > 1.0
        assert r["p_twins"] < 0.05
        assert r["net"]["sharpe"] > r["long_only_sharpe"]
    assert res["promote_to_confirmation"] is True


def test_pure_noise_shows_no_edge():
    data = _data(300, 23, drift=False)
    res = T.evaluate(data, 198201, 200312, n_twins=60)
    for t in T.TRIALS:
        r = res["trials"][t]
        assert abs(r["net"]["sharpe"]) < 0.6
        assert r["p_twins"] > 0.01
        assert r["net"]["sharpe"] < r["gross"]["sharpe"]   # costs are charged
    assert res["promote_to_confirmation"] is False
