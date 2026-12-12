"""E1 (replay_market_next_open_v1) and NOISEBAND study code: synthetic data only, hand-calculated expectations."""
import random

import pytest

from src.backtest import replay_market_next_open as E
from src.backtest.replay_market_next_open import MNQ, Intent, SessionBars, execute
from src.research import noise_band as NB


def bars(session, rows):
    """rows: (minute, open, high, low, close[, volume])."""
    rows = [r if len(r) == 6 else (*r, 100.0) for r in rows]
    m, o, h, l, c, v = zip(*rows)
    return SessionBars(session, list(m), list(o), list(h), list(l), list(c), list(v))


def flat_session(session, price=100.0, minutes=range(570, 960), drift=0.0):
    rows = []
    p = price
    for m in minutes:
        rows.append((m, p, p + 0.5, p - 0.5, p + drift))
        p += drift
    return bars(session, rows)


# ---------------- execution model ----------------

def test_long_hand_calculation():
    b = bars("2025-01-02", [(570, 100, 101, 99, 100), (599, 100, 101, 99, 100.5), (600, 101.0, 102, 100, 101.5),
                            (959, 109, 111, 108, 110.0)])
    r = execute(b, [Intent(600, 1, signal_price=100.5, stop=99.5)], MNQ, slip_ticks=1)
    (t,) = r["trades"]
    assert t["entry_fill"] == 101.25 and t["exit_fill"] == 109.75 and t["exit_reason"] == "SESSION_CLOSE"
    # (109.75 - 101.25) points * $2 - $1.22 = $15.78; risk 1.0 point = $2
    assert t["net_usd_per_contract"] == pytest.approx(15.78)
    assert t["net_R"] == pytest.approx(15.78 / 2.0)
    assert t["frictionless_R"] == pytest.approx(9.0)          # 110 - 101 over 1 point
    assert t["slippage_R"] == pytest.approx(-0.5) and t["fee_R"] == pytest.approx(-0.61)


def test_short_sign_and_three_tick_stress():
    b = bars("d", [(600, 100, 100, 99, 99), (959, 95, 96, 94, 95.0)])
    (t,) = execute(b, [Intent(600, -1, signal_price=100.0, stop=102.0)], MNQ, slip_ticks=3)["trades"]
    assert t["entry_fill"] == 99.25 and t["exit_fill"] == 95.75
    assert t["net_usd_per_contract"] == pytest.approx((99.25 - 95.75) * 2 - 1.22)
    assert t["risk_points"] == 2.0


def test_reversal_closes_and_opens_on_same_bar_with_slippage_on_both():
    b = bars("d", [(600, 100, 100, 100, 100), (630, 104, 104, 104, 104), (959, 98, 98, 98, 98)])
    r = execute(b, [Intent(600, 1, 100, 99), Intent(630, -1, 104, 105)], MNQ, 1)
    a, c = r["trades"]
    assert (a["exit_reason"], a["exit_fill"], a["side"]) == ("REVERSAL", 103.75, 1)
    assert (c["entry_fill"], c["side"], c["exit_fill"]) == (103.75, -1, 98.25)


def test_missing_bar_uses_next_available_and_no_bar_means_unfilled():
    b = bars("d", [(600 - 1, 100, 100, 100, 100), (603, 101, 101, 101, 101), (959, 102, 102, 102, 102)])
    (t,) = execute(b, [Intent(600, 1, 100, 99)], MNQ, 0)["trades"]
    assert t["entry_minute"] == 603 and t["entry_fill"] == 101
    b2 = bars("d", [(900, 100, 100, 100, 100)])
    r = execute(b2, [Intent(930, 1, 100, 99)], MNQ, 1)
    assert r["trades"] == [] and r["unfilled"][0]["reason"] == "NO_BAR_AFTER_CHECK"


def test_session_close_uses_last_bar_when_1559_missing_and_signal_exit():
    b = bars("d", [(600, 100, 100, 100, 100), (930, 101, 101, 101, 101), (955, 103, 103, 103, 103.5)])
    (t,) = execute(b, [Intent(600, 1, 100, 99)], MNQ, 0)["trades"]
    assert t["exit_minute"] == 955 and t["exit_fill"] == 103.5
    (t2,) = execute(b, [Intent(600, 1, 100, 99), Intent(930, 0)], MNQ, 0)["trades"]
    assert t2["exit_reason"] == "SIGNAL_EXIT" and t2["exit_fill"] == 101


def test_risk_floor_and_bad_inputs():
    b = bars("d", [(600, 100, 100, 100, 100), (959, 100, 100, 100, 100)])
    (t,) = execute(b, [Intent(600, 1, 100.0, 100.0)], MNQ, 0)["trades"]
    assert t["risk_points"] == MNQ.tick
    with pytest.raises(ValueError):
        execute(b, [Intent(600, 2, 100, 99)])
    with pytest.raises(ValueError):
        execute(b, [Intent(600, 1)])
    with pytest.raises(ValueError):
        bars("d", [(600, 1, 1, 1, 1), (600, 1, 1, 1, 1)])


def test_against_independent_arithmetic_on_random_paths():
    """Second implementation in plain arithmetic: random sessions, random intents, all trades must agree."""
    rng = random.Random(7)
    for trial in range(300):
        minutes = sorted(rng.sample(range(570, 960), 60))
        rows = []
        for m in minutes:
            o = 100 + rng.randint(-40, 40) * 0.25
            c = o + rng.randint(-8, 8) * 0.25
            rows.append((m, o, max(o, c) + 0.25, min(o, c) - 0.25, c))
        b = bars("s", rows)
        intents, side = [], 0
        for chk in NB.CHECKS:
            s = rng.choice((-1, 0, 1))
            intents.append(Intent(chk, s, 100.0, 100.0 - s * 1.0 if s else None) if s else Intent(chk, 0))
        slip = rng.choice((0, 1, 3))
        got = execute(b, intents, MNQ, slip)["trades"]
        # independent: walk checks, fill at first bar >= check
        exp, pos = [], None
        for it in intents:
            cur = pos[0] if pos else 0
            if it.side == cur:
                continue
            nxt = [r for r in rows if r[0] >= it.check]
            if not nxt:
                continue
            o = nxt[0][1]
            if pos:
                exp.append((pos[0], pos[1], o - pos[0] * slip * 0.25))
                pos = None
            if it.side:
                pos = (it.side, o + it.side * slip * 0.25)
        if pos:
            exp.append((pos[0], pos[1], rows[-1][4] - pos[0] * slip * 0.25))
        assert [(t["side"], t["entry_fill"], t["exit_fill"]) for t in got] == [(s, pytest.approx(a), pytest.approx(x)) for s, a, x in exp]


# ---------------- noise-band signals ----------------

def window(n_sessions, drift_last=0.0):
    return [flat_session(f"2025-01-{d + 1:02d}" if d < 31 else f"2025-02-{d - 30:02d}",
                         drift=(drift_last if d == n_sessions - 1 else 0.0)) for d in range(n_sessions)]


def test_warm_up_and_flat_days_trade_nothing():
    w = window(16)
    res = NB.run_window(w, "T1")
    assert res["trades"] == [] and res["skipped"]["WARM_UP"] == 14


def test_sigma_and_band_hand_calculation():
    # 14 history sessions each move +1% by 10:00 (close of the 09:59 bar = 101 vs open 100), then flat.
    hist = []
    for d in range(14):
        rows = [(m, 100.0, 100.5, 99.5, 100.0) for m in range(570, 599)] + [(599, 100, 101, 100, 101.0)]
        rows += [(m, 101.0, 101.5, 100.5, 101.0) for m in range(600, 960)]
        hist.append(bars(f"h{d:02d}", rows))
    # test day: opens 100 (prior close 101), 09:59 close 103 -> sigma(10:00) = 1%, Upper = max(100,101)*1.01 = 102.01
    rows = [(m, 100.0, 100.2, 99.8, 100.0, 1.0) for m in range(570, 599)] + [(599, 100, 103, 100, 103.0, 1.0)]
    rows += [(m, 103.0, 103.2, 102.8, 103.0, 1.0) for m in range(600, 960)]
    day = bars("d14", rows)
    recs = NB.intents_for_window(hist + [day])
    first = recs[-1]["intents"][0]
    assert first.check == 600 and first.side == 1
    vw = NB.vwap_through(day, NB.decision_bar(day, 600))
    assert first.stop == pytest.approx(max(101 * 1.01, vw))
    assert first.signal_price == 103.0


def test_vwap_above_band_keeps_the_rule_flat_and_sets_the_stop():
    hist = []
    for d in range(14):
        rows = [(m, 100.0, 100.5, 99.5, 100.0) for m in range(570, 599)] + [(599, 100, 101, 100, 101.0)]
        rows += [(m, 101.0, 101.5, 100.5, 101.0) for m in range(600, 960)]
        hist.append(bars(f"h{d:02d}", rows))
    # Heavy volume traded high (VWAP ~ 104.7), then price eases to 103: above Upper (102.01) but below VWAP -> flat.
    rows = [(570, 100.0, 100.2, 99.8, 100.0, 1.0)] + [(m, 105.0, 105.2, 104.8, 105.0, 1000.0) for m in range(571, 599)]
    rows += [(599, 104, 104, 103, 103.0, 1.0)] + [(m, 103.0, 103.2, 102.8, 103.0, 1.0) for m in range(600, 960)]
    recs = NB.intents_for_window(hist + [bars("d14", rows)])
    assert recs[-1]["intents"][0].side == 0
    # Same day closing at 106 at 09:59: long, and the stop is VWAP (above Upper).
    rows[29] = (599, 105, 106, 105, 106.0, 1.0)
    day = bars("d14", rows)
    first = NB.intents_for_window(hist + [day])[-1]["intents"][0]
    vw = NB.vwap_through(day, NB.decision_bar(day, 600))
    assert first.side == 1 and vw > 101 * 1.01 and first.stop == pytest.approx(vw)


def _hist_day(name, contract="NQH5"):
    rows = [(m, 100.0, 100.5, 99.5, 100.0) for m in range(570, 599)] + [(599, 100, 101, 100, 101.0)]
    rows += [(m, 101.0, 101.5, 100.5, 101.0) for m in range(600, 960)]
    m, o, h, l, c, v = zip(*[(*r, 100.0) for r in rows])
    return SessionBars(name, list(m), list(o), list(h), list(l), list(c), list(v), contract)


def test_roll_session_anchors_on_the_open():
    hist = [_hist_day(f"h{d:02d}") for d in range(14)]
    rows = [(m, 100.0, 100.2, 99.8, 100.0, 1.0) for m in range(570, 599)] + [(599, 100, 103, 100, 103.0, 1.0)]
    rows += [(m, 103.0, 103.2, 102.8, 103.0, 1.0) for m in range(600, 960)]
    m, o, h, l, c, v = zip(*rows)
    day = SessionBars("d14", list(m), list(o), list(h), list(l), list(c), list(v), "NQM5")
    rec = NB.intents_for_window(hist + [day])[-1]
    first = rec["intents"][0]
    assert "ROLL_OPEN_ANCHOR" in rec["skipped"]
    vw = NB.vwap_through(day, NB.decision_bar(day, 600))
    assert first.side == 1 and first.stop == pytest.approx(max(100 * 1.01, vw))   # anchor 100 (open), not 101


def test_sigma_skips_sessions_without_a_value_within_20():
    hist = [_hist_day(f"h{d:02d}") for d in range(15)]
    short = SessionBars("early", list(range(570, 780)), [101.0] * 210, [101.5] * 210, [100.5] * 210, [101.0] * 210,
                        [1.0] * 210, "NQH5")                     # early close: no value at checks after 13:00
    w = hist + [short, _hist_day("d16")]
    rec = NB.intents_for_window(w)[-1]
    checks = [i.check for i in rec["intents"]]
    assert 930 in checks and not any(s.endswith("NO_DATA") for s in rec["skipped"])


def test_no_look_ahead_prefix_invariance():
    rng = random.Random(3)

    def rand_session(name, seed):
        r = random.Random(seed)
        p, rows = 100.0, []
        for m in range(570, 960):
            o = p
            p = round((p + r.choice((-0.25, 0, 0.25)) * r.randint(1, 4)) * 4) / 4
            rows.append((m, o, max(o, p) + 0.25, min(o, p) - 0.25, p, float(r.randint(1, 50))))
        return bars(name, rows)

    w = [rand_session(f"s{d:02d}", d) for d in range(20)]
    base = NB.intents_for_window(w)
    for check in NB.CHECKS:
        # change every bar of the last session starting at or after `check`, and add a future session
        last = w[-1]
        keep = [i for i, m in enumerate(last.minutes) if m < check]
        rows = [(last.minutes[i], last.open[i], last.high[i], last.low[i], last.close[i], last.volume[i]) for i in keep]
        rows += [(m, 50.0, 60.0, 40.0, 55.0, 999.0) for m in last.minutes if m >= check]
        altered = w[:-1] + [bars(last.session, rows), rand_session("future", 99)]
        got = NB.intents_for_window(altered)
        before = lambda rec: [(i.check, i.side, i.stop) for i in rec["intents"] if i.check <= check]
        assert before(got[19]) == before(base[19])
        assert [r["intents"] for r in got[:19]] == [r["intents"] for r in base[:19]]


def test_t2_is_flat_from_1530():
    w = window(15) + [flat_session("2025-02-01", drift=0.05)]
    t1 = NB.run_window(w, "T1")["trades"]
    t2 = NB.run_window(w, "T2")["trades"]
    assert t1 and all(t["exit_minute"] == 959 for t in t1)
    assert t2 and all(t["exit_minute"] <= 930 for t in t2)


# ---------------- statistics ----------------

def test_benchmark_and_bootstrap_are_deterministic_and_sane():
    rng = random.Random(1)
    trades = []
    for i in range(200):
        side = rng.choice((-1, 1))
        e, x = 100.0, 100.0 + side * rng.choice((1.0, -0.5))   # the rule picks the right side more often
        tr = {"session": f"s{i // 2}", "side": side, "entry_open": e, "exit_raw": x, "risk_points": 1.0}
        tr["net_R"] = NB.twin_net_R(tr, side)
        trades.append(tr)
    a = NB.random_direction_benchmark(trades, draws=300, seed=5)
    b = NB.random_direction_benchmark(trades, draws=300, seed=5)
    assert a == b and a["p_value"] < 0.01 and a["random_mean_p95"] < a["actual_mean_net_R"]
    ci = NB.clustered_bootstrap_ci(trades, draws=500)
    assert ci[0] < sum(t["net_R"] for t in trades) / 200 < ci[1]
    assert NB.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == {"a": 0.03, "c": 0.06, "b": 0.06}


def test_condition_map_features_use_prior_sessions_only():
    w = window(20)
    f = NB.session_features(w)
    assert w[0].session not in f and set(f[w[5].session]) == {"prior_nr4", "prior_rsi5", "prior_realized_vol", "gap"}
    t = {"session": w[16].session, "side": 1, "entry_check": 600, "net_R": 0.5}
    cm = NB.condition_map([t], f)
    assert cm["side"] == {"long": {"n": 1, "mean_net_R": 0.5, "sd": 0.0}} and cm["entry_time"]["10:00-11:30"]["n"] == 1


def test_module_reads_no_files_and_broker_disabled():
    import ast
    import inspect
    for mod in (NB, E):
        tree = ast.parse(inspect.getsource(mod))
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        imports = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                   for a in (n.names if isinstance(n, ast.Import) else [type("x", (), {"name": n.module or ""})])}
        assert "open" not in calls and not imports & {"pandas", "pathlib", "os", "io", "requests", "gzip", "pickle"}
        assert "research_workbench" not in inspect.getsource(mod) and "research_execution" not in inspect.getsource(mod)
    assert E.BROKER_EXECUTION_ENABLED is False


def test_run_script_end_to_end_on_synthetic_data(tmp_path, monkeypatch):
    """The one-shot run must not fail on a bug: exercise the whole script on synthetic sessions."""
    import importlib.util
    from pathlib import Path
    from src.research import noise_band_data as D
    from src.research import experiment_registry as REG
    spec_ = importlib.util.spec_from_file_location("nb_run", Path(__file__).resolve().parents[1] / "scripts/research/noise_band_run.py")
    run = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(run)

    def synth(seed, n=40, contract="NQZ4"):
        r = random.Random(seed)
        out = []
        for d in range(n):
            p, rows = 100.0, []
            for m in range(570, 960):
                o = p
                p = round((p + r.choice((-1, 1)) * 0.25 * r.randint(0, 6) + (0.25 if d % 3 == 0 else 0)) * 4) / 4
                rows.append((m, o, max(o, p) + 0.25, min(o, p) - 0.25, p, float(r.randint(1, 50))))
            m_, o_, h_, l_, c_, v_ = zip(*rows)
            out.append(SessionBars(f"2020-{1 + d // 28:02d}-{1 + d % 28:02d}", list(m_), list(o_), list(h_), list(l_),
                                   list(c_), list(v_), contract if d < n // 2 else "NQH5"))
        return out

    fake_spec = {"inputs_sha256": {}, "benchmark": {"draws": 200, "seed": 1}, "dsr": {"family_trials": 5},
                 "holm_family": ["T1", "T3", "T4"],
                 "decisions": {"invalid_if_unfilled_share_above": 0.02, "min_t1_trades": 300, "alpha": 0.05,
                               "min_random_percentile": 95}}
    monkeypatch.setattr(run, "preflight", lambda: {"spec": fake_spec, "spec_sha256": "x" * 64})
    monkeypatch.setattr(run, "OUT", tmp_path / "RESULT.json")
    monkeypatch.setattr(D, "load", lambda arm, pinned=None: (synth({"T1": 1, "T3": 2, "T4": 3}[arm]), {arm: {}}))
    monkeypatch.setattr(REG, "registry_multiple_testing", lambda: {"registered_trials": 821})
    assert run.main(["--approved"]) == 0
    import json as _j
    res = _j.loads((tmp_path / "RESULT.json").read_text())
    assert set(res["arms"]) == {"T1", "T2", "T3", "T4"} and res["verdict"] in (
        "INSUFFICIENT_SAMPLE", "DISCOVERY_SUPPORTED", "DECAYED_AFTER_PUBLICATION", "NO_SUPPORTED_EDGE", "INVALID_TEST")
    assert all(res["arms"][a]["base_1_tick"]["trades"] > 5 and "dsr" in res["arms"][a] for a in res["arms"])
    assert "prior_nr4" in res["condition_map_C1"] and set(res["holm"]) <= {"T1", "T3", "T4"}
    with pytest.raises(SystemExit):
        run.main([])
