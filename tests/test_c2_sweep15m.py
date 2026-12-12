"""C2-SWEEP-15M v1 reference engine: rules on synthetic bars (no market data)."""
import math

from src.research import c2_sweep15m as E

SLOTS = list(range(570, 960, 5))           # 09:30 .. 15:55 starts, 78 bars


def flat_day(d8, px, rng=1.0, vol=100.0):
    return [(d8, m, px, px + rng, px - rng, px, vol) for m in SLOTS]


def trend_days(n, start=100.0, step=0.25, base=20250101):
    """n sessions of a steady rise: builds ATR, BVC history and an up 15m trend."""
    rows, px = [], start
    for k in range(n):
        d8 = base + k
        for m in SLOTS:
            rows.append((d8, m, px, px + 1.0, px - 1.0, px + step, 100.0))
            px += step
    return rows, px


def test_tick_toward_rounds_against_the_trader():
    assert E.tick_toward(100.10, 1) == 100.0
    assert E.tick_toward(100.10, -1) == 100.25
    assert E.tick_toward(100.25, 1) == 100.25


def test_roll_sessions_from_contracts():
    c = {20250613: "M5", 20250616: "U5", 20250617: "U5", 20250620: "U5"}
    assert E.roll_sessions_from_contracts(c) == {20250616}


def _sweep_session(d8, prior_lo, entry_open):
    """09:30-09:45 drift above the prior low, 09:50 bar sweeps it and reclaims, then flat."""
    out = []
    for m in SLOTS:
        if m < 585:
            out.append((d8, m, prior_lo + 5, prior_lo + 6, prior_lo + 4, prior_lo + 5, 100.0))
        elif m == 585:
            out.append((d8, m, prior_lo + 1, prior_lo + 2, prior_lo - 3, prior_lo + 1, 100.0))   # low <= pl - tick, close >= pl + tick
        elif m == 590:
            out.append((d8, m, entry_open, entry_open + 1, entry_open - 1, entry_open, 100.0))
        else:
            out.append((d8, m, entry_open, entry_open + 1, entry_open - 1, entry_open, 100.0))
    return out


def test_long_sweep_trades_in_both_tracks_when_trend_is_up():
    rows, px = trend_days(30)
    eng = E.Engine("NQ", n_twins=5)
    for r in rows:
        eng.feed(*r)
    assert eng.htf == 1
    prior_lo = eng.cur_hl[1]
    d8 = 20250201
    for r in _sweep_session(d8, prior_lo, prior_lo + 1):
        eng.feed(*r)
    eng.finish()
    ev = [e for e in eng.out if e["date"] == d8]
    assert len(ev) == 1
    e = ev[0]
    assert (e["d"], e["status"], e["k1"], e["k2"], e["j"]) == (1, "OK", 1, 1, 3)
    assert e["stop"] == prior_lo - 3 - 0.25
    assert e["entry"] == prior_lo + 1 and math.isclose(e["risk"], 4.25)
    assert e["X3_why"] == "C" and e["tn"] == 5


def test_gap_beyond_limit_is_skipped_and_counted():
    rows, px = trend_days(30)
    eng = E.Engine("NQ", n_twins=2)
    for r in rows:
        eng.feed(*r)
    prior_lo = eng.cur_hl[1]
    d8 = 20250201
    for r in _sweep_session(d8, prior_lo, prior_lo + 1 + 50):      # next open far above close + 0.25 ATR
        eng.feed(*r)
    eng.finish()
    ev = [e for e in eng.out if e["date"] == d8]
    assert ev and ev[0]["status"] == "GAP_SKIP" and ev[0]["k2"] == 0
    assert eng.census[(202502, "c2_skips")] == 1


def test_counter_trend_sweep_is_c1_only():
    rows, px = trend_days(30, step=-0.25, start=500.0)
    eng = E.Engine("NQ", n_twins=2)
    for r in rows:
        eng.feed(*r)
    assert eng.htf == -1
    prior_lo = eng.cur_hl[1]
    d8 = 20250201
    for r in _sweep_session(d8, prior_lo, prior_lo + 1):
        eng.feed(*r)
    eng.finish()
    e = [e for e in eng.out if e["date"] == d8][0]
    assert (e["k1"], e["k2"], e["htf"]) == (1, 0, -1)


def test_roll_session_and_protected_window_emit_nothing():
    rows, px = trend_days(30)
    eng = E.Engine("NQ", n_twins=2, roll_sessions={20250201})
    for r in rows:
        eng.feed(*r)
    prior_lo = eng.cur_hl[1]
    for r in _sweep_session(20250201, prior_lo, prior_lo + 1):
        eng.feed(*r)
    eng.finish()
    assert not [e for e in eng.out if e["date"] == 20250201]
    rows2, _ = trend_days(30, base=20230101)
    assert E.run_bars(rows2, n_twins=1) == []


def test_flow_exit_and_stop_first():
    O = [10.0, 10.0, 10.0, 10.0]
    H = [11.0, 11.0, 11.0, 11.0]
    L = [9.0, 9.0, 9.0, 9.0]
    C = [10.0, 10.0, 9.5, 10.0]
    P = [None, None, -2.5, None]
    out = E._simulate(O, H, L, C, P, 1, 1, 8.0, 14.0, 3)
    assert out["X2"] == (10.0, "F") and out["X1"] == (10.0, "C") and out["X3"] == (10.0, "C")
    out = E._simulate(O, H, [9.0, 7.0, 9.0, 9.0], C, P, 1, 1, 8.0, 14.0, 3)
    assert all(v == (8.0, "S") for v in out.values())


def test_export_parse_and_score_roundtrip():
    rows = []
    for k in range(3):
        r = E.COSTS["NQ"][0]
        comment = (f"E|d8=2015010{k + 5}|dir=1|j=4|htf=1|st=OK|k1=1|k2=1|en=100|sp=96|rk=4|best=8|tn=100"
                   f"|r1={(8 - 1.41) / 4}|r2={(2 - 1.41) / 4}|r3={(4 - 1.41) / 4}|t1=0|t2=0|t3=0|w1=T|w2=F|w3=C")
        rows.append({"Trade #": str(k + 1), "Type": "Entry long", "Signal": comment})
        rows.append({"Trade #": str(k + 1), "Type": "Exit long", "Signal": "M_EXIT"})
    ev = E.events_from_export(rows)
    assert len(ev) == 3 and math.isclose(ev[0]["X1_g"], 2.0) and math.isclose(ev[0]["X1_rs"], (8 - 2.41) / 4)
    s = E.score(ev)
    assert s["exits"]["X1"]["n"] == 3 and s["best_exit"] == "X1" and not s["promote_to_confirmation"]


def test_analysis_pools_markets_and_builds_controls(tmp_path):
    import csv
    import importlib.util
    spec = importlib.util.spec_from_file_location("c2a", "scripts/research/c2_sweep15m_analyse.py")
    A = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(A)

    def write(path, rows):
        with path.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["Trade #", "Type", "Signal"])
            w.writeheader()
            for k, c in enumerate(rows, 1):
                w.writerow({"Trade #": k, "Type": "Entry long", "Signal": c})
                w.writerow({"Trade #": k, "Type": "Exit long", "Signal": "M_EXIT"})

    ok = "E|d8={d}|dir=1|j=4|htf={h}|st=OK|k1=1|k2={k2}|en=100|sp=96|rk=4|best=8|tn=100|r1=0.5|r2=0.1|r3=0.2|t1=0|t2=0|t3=0|w1=T|w2=F|w3=C"
    write(tmp_path / "nq.csv", [ok.format(d=20150105, h=1, k2=1), ok.format(d=20110105, h=1, k2=1)])   # second is outside the window
    write(tmp_path / "es.csv", [ok.format(d=20150106, h=-1, k2=0)])
    ev = A.pooled(tmp_path / "nq.csv", tmp_path / "es.csv", 20120201, 20181231)
    assert sorted(e["market"] for e in ev) == ["ES", "NQ"]
    s = E.score(ev, "k2")
    assert s["exits"]["X1"]["n"] == 1
    c = A.controls(ev)
    assert c["C1_shape"]["exits"]["X1"]["n"] == 2 and c["counter_trend_sweeps"]["exits"]["X1"]["n"] == 1
    assert c["C2_ES_only"]["exits"]["X1"]["n"] == 0
