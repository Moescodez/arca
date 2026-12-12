"""ARCA-SECTOR-RS-v1 core: causality, schedule integrity, cost accounting and statistics on synthetic data."""
import numpy as np
import pandas as pd
import pytest

from src.research import sector_rs as S

SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]


def prices(n=700, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("1999-01-04", periods=n)
    data = {t: 50 * np.cumprod(1 + rng.normal(0.0003, 0.01, n)) for t in SECTORS + ["SPY"]}
    return pd.DataFrame(data, index=idx)


def test_signal_uses_only_closes_up_to_j_minus_skip():
    p = prices()
    j = 400
    rs, own = S.relative_strength(p, SECTORS, j)
    q = p.copy()
    q.iloc[j - S.SKIP + 1:] *= 3.0          # any change after j-21 must not move the signal
    rs2, _ = S.relative_strength(q, SECTORS, j)
    assert np.allclose(rs, rs2)
    q2 = p.copy()
    q2.iloc[j - S.SKIP] *= 1.5
    assert not np.allclose(rs, S.relative_strength(q2, SECTORS, j)[0])


def test_rank_by_rs_equals_rank_by_own_return_and_ties_follow_universe_order():
    p = prices()
    rs, own = S.relative_strength(p, SECTORS, 400)
    assert np.array_equal(S.top_k(rs), S.top_k(own))
    w = S.top_k(np.zeros(9))
    assert list(np.nonzero(w)[0]) == [0, 1, 2] and w.sum() == pytest.approx(1)


def test_schedule_is_non_overlapping_causal_and_inside_the_window():
    p = prices(900)
    for weeks in (1, 4, 8, 12):
        sched = S.schedule(p.index, "1999-07-01", "2001-06-30", weeks)
        assert sched and all(j >= S.FORM + S.SKIP and e == j + 1 for j, e, x in sched)
        assert all(a[2] == b[1] for a, b in zip(sched, sched[1:]))      # each exit is the next entry: contiguous, no overlap
        assert p.index[sched[-1][2]] <= pd.Timestamp("2001-06-30")
        assert p.index[sched[0][0]] >= pd.Timestamp("1999-07-01")


def test_costs_charge_turnover_on_drifted_weights_from_cash():
    rets = np.array([[0.10, 0.0, 0.0], [0.0, 0.0, 0.0]])
    w = np.array([[[0.5, 0.5, 0.0]], [[0.5, 0.5, 0.0]]])
    net = S.run_portfolios(w, rets, 0.001, np.array([1.0, 1.0, 0.0]))[:, 0]
    assert net[0] == pytest.approx(0.05 - 0.001 * 1.0)            # initial buy: turnover 1 from cash
    drift = np.array([0.55, 0.5]) / 1.05
    assert net[1] == pytest.approx(0.0 - 0.001 * np.abs(np.array([0.5, 0.5]) - drift).sum())
    cash_only = S.run_portfolios(np.array([[[0, 0, 1.0]]]), np.array([[0.0, 0.0, 0.01]]), 0.001, np.array([1.0, 1.0, 0.0]))
    assert cash_only[0, 0] == pytest.approx(0.01)                    # cash legs cost nothing


def test_cash_accrual_and_holm_and_bootstrap_reproducible():
    irx = pd.Series([5.04] * 10)
    assert S.cash_return(irx, 0, 5) == pytest.approx((1 + 0.0504 / 252) ** 5 - 1)
    assert S.holm({"a": 0.01, "b": 0.04, "c": 0.5}) == {"a": 0.03, "b": 0.08, "c": 0.5}
    x = np.random.default_rng(1).normal(0, 1, 60)
    a = S.stationary_bootstrap_ci(x, 3, 300, 7)
    assert a == S.stationary_bootstrap_ci(x, 3, 300, 7) and a["ci95"][0] < x.mean() < a["ci95"][1]
