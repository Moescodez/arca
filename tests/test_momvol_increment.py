"""MOMVOL-INCREMENT-SCREEN-v2 draft: synthetic tests only. No market data, registry or file is read by the screen."""
import ast
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from scripts.research import momvol_increment_synthetic as G
from src.research import momvol as M
from src.research import momvol_census as C
from src.research import momvol_increment as S


@pytest.fixture(scope="module")
def bars():
    return G.price_path(7)[0]


@pytest.fixture(scope="module")
def events(bars):
    return S.collect(bars)


def test_screen_has_no_route_to_data_files_or_registry():
    tree = ast.parse(Path(S.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "math", "dataclasses", "statistics", "typing", "numpy", "src.research"}
    from_src = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "src.research" for a in n.names}
    assert from_src == {"momvol", "momvol_census"}
    calls = {getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not calls & {"open", "read_text", "read_bytes", "load", "loadtxt", "genfromtxt", "read_csv", "fromfile"}


def test_events_reproduce_the_unchanged_census_engine(bars, events):
    census = C.Census()
    for b in bars:
        census.step(b)
    census.finish()
    for arm, mask in (("MOM", events.arm == 0), ("SIG", (events.arm == 0) & events.highvol), ("RND", events.arm == 1)):
        i = C.KIDX[(arm, S.HORIZON, "ALL", 0)]
        assert int(mask.sum()) == census.N[i]
        assert math.isclose(float(events.x[mask].sum()), census.S1[i], abs_tol=1e-6)
    assert events.impulse[events.arm == 0].all()


def test_rolling_threshold_window_evicts_after_250_sessions(bars):
    engine, history, day, checked = S.Collector(), [], None, 0
    for b in bars:
        if b.d8 != day and day is not None:
            values, full = list(engine.m_day), not engine.nf
            engine.step(b)
            if full:
                history.append(values)
            if len(history) > M.LOOKBACK and checked < 30:
                want = M.cut([v for d in history[-M.LOOKBACK:] for v in d], 2, 3)
                assert engine.thr["m"] == want and len(engine.m_hist.days) == M.LOOKBACK
                checked += 1
        else:
            engine.step(b)
        day = b.d8
        if checked >= 30:
            break
    assert checked == 30


def test_changing_the_future_cannot_change_an_earlier_event(bars, events):
    cut_day = bars[len(bars) // 2].d8
    altered = [b if b.d8 < cut_day else M.Bar(b.d8, b.minute, b.open * 2, b.high * 2, b.low * 2, b.close * 2,
                                              b.volume * 7, b.nonfull) for b in bars]
    other = S.collect(altered)
    before, after = events.d8 < cut_day, other.d8 < cut_day
    for f in ("arm", "d8", "minute", "side", "terc", "size", "impulse", "highvol", "x"):
        assert np.array_equal(getattr(events, f)[before], getattr(other, f)[after]), f


def test_changing_bars_after_a_decision_cannot_change_that_decision(bars, events):
    late = np.flatnonzero((events.d8 > bars[len(bars) // 2].d8) & (events.minute == 700))[0]
    d8, minute = int(events.d8[late]), int(events.minute[late])
    altered = [b if (b.d8, b.minute) <= (d8, minute) else M.Bar(b.d8, b.minute, b.open + 50, b.high + 50, b.low + 50,
                                                               b.close + 50, b.volume * 3, b.nonfull) for b in bars]
    other = S.collect(altered)
    upto = lambda e: (e.d8 < d8) | ((e.d8 == d8) & (e.minute <= minute))
    for f in ("arm", "d8", "minute", "side", "terc", "size", "impulse", "highvol"):
        assert np.array_equal(getattr(events, f)[upto(events)], getattr(other, f)[upto(other)]), f


@pytest.mark.parametrize("damage", ["missing", "order", "ohlc", "window", "mixed_flag", "nan"])
def test_bad_input_is_refused(bars, damage):
    start = next(i for i, b in enumerate(bars) if not b.nonfull and b.minute == M.OPENM)
    day = [replace(b) for b in bars[start:start + 78]]
    if damage == "missing":
        del day[10]
    elif damage == "order":
        day[4], day[5] = day[5], day[4]
    elif damage == "ohlc":
        day[3].high = day[3].low - 1
    elif damage == "window":
        for b in day:
            b.d8 = 20190603
    elif damage == "mixed_flag":
        day[6].nonfull = True
    else:
        day[2].close = float("nan")
    with pytest.raises(ValueError):
        S.collect(day)


def test_lockout_allows_one_position_at_a_time():
    d = np.array([1, 1, 1, 1, 1, 2])
    m = np.array([600, 605, 685, 690, 780, 605])
    assert S.lockout(d, m).tolist() == [True, False, False, True, True, True]


def test_clustered_estimates_match_direct_computation():
    y = np.array([1., 2., 3., 5., 8., 13., 2., 1.])
    g = np.array([1, 1, 2, 2, 3, 3, 4, 4])
    m = S.clustered_mean(y, g)
    score = np.array([(y[g == c] - y.mean()).sum() for c in (1, 2, 3, 4)])
    assert math.isclose(m["se"], math.sqrt(4 / 3 * (score @ score)) / 8)
    x = np.array([0., 1., 0., 1., 1., 0., 1., 0.])
    X = np.column_stack([x, np.ones(8)])
    beta = np.linalg.solve(X.T @ X, X.T @ y)
    e = y - X @ beta
    meat = sum(np.outer(X[g == c].T @ e[g == c], X[g == c].T @ e[g == c]) for c in (1, 2, 3, 4))
    inv = np.linalg.inv(X.T @ X)
    want = math.sqrt(4 / 3 * 7 / 6 * (inv @ meat @ inv)[0, 0])
    got = S.clustered_effect(y, x, np.ones((8, 1)), g)
    assert math.isclose(got["estimate"], beta[0]) and math.isclose(got["se"], want)


def test_size_only_effect_is_not_credited_to_volume(events):
    mom = events.arm == 0
    size = events.size
    pure = 2.0 * (size >= np.quantile(size[mom], 0.7))          # no noise: only the impulse's size matters
    v = events.highvol[mom].astype(float)
    adjusted = S.clustered_effect(pure[mom], v, S.impulse_controls(events.minute[mom], events.side[mom], events.terc[mom],
                                                                   size[mom]), events.d8[mom])
    naive = S.clustered_effect(pure[mom], v, np.ones((int(mom.sum()), 1)), events.d8[mom])
    assert naive["estimate"] > 0.1 and abs(adjusted["estimate"]) < 0.02


def test_planted_effects_get_the_right_label(events):
    sig = events.impulse & events.highvol
    flat = replace(events, x=np.random.default_rng(1).normal(0, 1.0, len(events.x)))
    assert S.analyse(replace(flat, x=flat.x + 0.8 * sig))["verdict"] == "PASS_TO_CONFIRMATION"
    assert S.analyse(flat)["verdict"] == "ECONOMICALLY_EXCLUDED"
    assert S.analyse(replace(flat, x=flat.x + 0.8 * events.impulse))["verdict"] == "NO_VOLUME_INCREMENT_DEMONSTRATED"
    assert S.analyse(replace(flat, x=flat.x + 2.5 * sig * (events.d8 // 10000 == 2012)))["verdict"] == "NOT_ROBUST"


def test_too_little_data_is_insufficient_never_a_failure(events):
    assert S.analyse(replace(events, sessions=S.MIN_SESSIONS - 1))["verdict"] == "INSUFFICIENT_OBSERVATIONS"


def test_verdict_precedence():
    ok = {"p": 0.001, "passed": True, "upper95": 1.0}
    no = {"p": 0.4, "passed": False, "upper95": 1.0}
    low = {"p": 0.9, "passed": False, "upper95": 0.05}
    v = {"a": True}
    label = lambda *a: S.verdict(*a)["verdict"]
    assert label(ok, ok, ok, v) == "PASS_TO_CONFIRMATION"
    assert label(ok, ok, ok, {"a": False}) == "NOT_ROBUST"
    assert label(low, ok, ok, v) == "ECONOMICALLY_EXCLUDED"
    assert label(no, ok, ok, v) == "INCONCLUSIVE_INSUFFICIENT_PRECISION"
    assert label(ok, no, ok, v) == "NO_VOLUME_INCREMENT_DEMONSTRATED"
    assert label(ok, ok, no, v) == "NOT_BETTER_THAN_RANDOM_TIMING"
    assert label({**ok, "p": None}, ok, ok, v) == "INVALID"
