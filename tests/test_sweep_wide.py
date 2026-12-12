"""SWEEP-WIDE v1 reference engine: rules on synthetic bars (no market data)."""
import math

from src.research import sweep_wide as W
from tests.test_c2_sweep15m import SLOTS, trend_days


def _session(d8, prior_lo, entry_open, after=None):
    out = []
    for m in SLOTS:
        if m < 585:
            out.append((d8, m, prior_lo + 5, prior_lo + 6, prior_lo + 4, prior_lo + 5, 100.0))
        elif m == 585:
            out.append((d8, m, prior_lo + 1, prior_lo + 2, prior_lo - 3, prior_lo + 1, 100.0))
        else:
            px = entry_open if after is None else after(m, entry_open)
            out.append((d8, m, px, px + 1, px - 1, px, 100.0))
    return out


def _run(session_fn, trend_step=0.25, n_twins=5):
    rows, _ = trend_days(30, step=trend_step, start=100.0 if trend_step > 0 else 500.0)
    eng = W.Engine("NQ", n_twins=n_twins)
    for r in rows:
        eng.feed(*r)
    pl = eng.cur_hl[1]
    atr_before = eng.atr
    for r in session_fn(pl):
        eng.feed(*r)
    eng.finish()
    return [e for e in eng.out if e["date"] == 20250201], pl, atr_before


def test_stops_sit_k_atr_beyond_the_swept_extreme_and_risk_is_wider():
    ev, pl, _ = _run(lambda pl: _session(20250201, pl, pl + 1))
    assert len(ev) == 1
    e = ev[0]
    a = e["atr"]
    assert e["stop05"] == W.C2.tick_toward(pl - 3 - 0.25 - 0.5 * a, 1)
    assert e["stop10"] == W.C2.tick_toward(pl - 3 - 0.25 - 1.0 * a, 1)
    assert e["stop10"] < e["stop05"] < pl - 3
    assert e["risk10"] > e["risk05"] > 4.25
    assert e["S05_CL_why"] == "C" and e["tn"] == 5
    assert math.isclose(e["S05_CL_r"], (0 - 1.41) / e["risk05"])     # flat session: exits at the entry price


def test_counter_trend_sweeps_are_traded_and_labelled():
    ev, _, _ = _run(lambda pl: _session(20250201, pl, pl + 1), trend_step=-0.25)
    assert ev and ev[0]["status"] == "OK" and ev[0]["htf"] == -1


def test_gap_skip_keeps_the_side_open_for_a_later_signal():
    def sess(pl):
        rows = _session(20250201, pl, pl + 60)                  # first sweep gaps away
        rows = [r for r in rows if r[1] < 600]
        for m in [m for m in SLOTS if m >= 600]:
            if m == 600:
                rows.append((20250201, m, pl + 1, pl + 2, pl - 3, pl + 1, 100.0))   # second sweep at 10:00
            else:
                rows.append((20250201, m, pl + 1, pl + 2, pl, pl + 1, 100.0))
        return rows
    ev, _, _ = _run(sess)
    assert [e["status"] for e in ev] == ["GAP_SKIP", "OK"]


def test_two_r_target_and_stop_first():
    O = [10.0, 10.0, 10.0, 10.0]
    H = [10.5, 12.5, 10.5, 10.5]
    L = [9.5, 9.5, 9.5, 9.5]
    assert W._sim(O, H, L, 1, 1, 10.0, 9.0, 1.0, 3) == (12.0, "T", 10.0, "C")
    L2 = [9.5, 8.5, 9.5, 9.5]
    assert W._sim(O, H, L2, 1, 1, 10.0, 9.0, 1.0, 3) == (9.0, "S", 9.0, "S")


def test_export_roundtrip_and_score():
    rows = []
    for k in range(4):
        c = (f"W|d8=2019010{k + 2}|dir=1|j=4|htf=0|st=OK|en=100|sp5=95|sp10=90|rk5=5|rk10=10|best=12|tn=100"
             f"|r1={(10 - 1.41) / 5}|r2={(3 - 1.41) / 5}|r3={(-10 - 1.41) / 10}|r4={(3 - 1.41) / 10}|t1=0|t2=0|t3=0|t4=0|w1=T|w2=C|w3=S|w4=C")
        rows += [{"Trade #": str(k + 1), "Type": "Entry long", "Signal": c}, {"Trade #": str(k + 1), "Type": "Exit long", "Signal": "M_EXIT"}]
    ev = W.events_from_export(rows, "NQ")
    assert len(ev) == 4 and math.isclose(ev[0]["S05_2R_g"], 2.0) and math.isclose(ev[0]["S10_2R_g"], -1.0)
    s = W.score(ev)
    assert s["best_trial"] == "S05_2R" and s["trials"]["S05_2R"]["n"] == 4 and not s["promote_to_confirmation"]
    assert math.isclose(s["trials"]["S05_2R"]["cost_share_median"], 1.41 / 5)


def test_analysis_pools_and_splits(tmp_path):
    import csv
    import importlib.util
    spec = importlib.util.spec_from_file_location("swa", "scripts/research/sweep_wide_analyse.py")
    A = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(A)
    row = ("W|d8={d}|dir=1|j=4|htf={h}|st=OK|en=100|sp5=95|sp10=90|rk5=5|rk10=10|best=12|tn=100"
           "|r1=0.5|r2=0.1|r3=0.2|r4=0.1|t1=0|t2=0|t3=0|t4=0|w1=T|w2=C|w3=C|w4=C")
    for name, rows in (("nq.csv", [row.format(d=20190103, h=1), row.format(d=20210104, h=1)]), ("es.csv", [row.format(d=20200106, h=-1)])):
        with (tmp_path / name).open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["Trade #", "Type", "Signal"])
            w.writeheader()
            for k, c in enumerate(rows, 1):
                w.writerow({"Trade #": k, "Type": "Entry long", "Signal": c})
                w.writerow({"Trade #": k, "Type": "Exit long", "Signal": "M_EXIT"})
    ev = A.pooled(tmp_path / "nq.csv", tmp_path / "es.csv", 20190102, 20201231)
    assert len(ev) == 2
    c = A.controls(ev)
    assert c["with_15m_trend"]["trials"]["S05_2R"]["n"] == 1 and c["against_15m_trend"]["trials"]["S05_2R"]["n"] == 1
    assert c["year_2019"]["trials"]["S10_CL"]["n"] == 1 and c["ES_only"]["trials"]["S10_CL"]["n"] == 1
