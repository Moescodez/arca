"""Tests for the MNQ-SWEEP-IFVG-v2-TV Python twin and its Pine generator. Synthetic bars only; no market data."""
from __future__ import annotations

import random
import subprocess
import sys
from pathlib import Path

import pandas as pd

from src.backtest import replay_engine as base
from src.research import sweep_ifvg as v1
from src.research import sweep_ifvg_tv as X

ROOT = Path(__file__).resolve().parents[1]


def rth_session(d8, closes_rng, start, roll=0, vol=1000.0):
    bars, c = [], start
    for k in range(78):
        o = c
        c = o + closes_rng.randint(-8, 8)
        h = max(o, c) + closes_rng.randint(0, 6)
        l = min(o, c) - closes_rng.randint(0, 6)
        bars.append(X.Bar(d8, 570 + 5 * k, o / 4, h / 4, l / 4, c / 4, vol, roll))
    return bars, c


def run(bars, research=True):
    e = X.Engine(research=research)
    for b in bars:
        e.step(b)
    return e.finish()


def test_generated_pine_is_current():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/tradingview/build_sweep_ifvg.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_setup_logic_matches_v1_rules_on_rth_only_sessions():
    """With no overnight bars the only level is PDL; v2's signals must equal v1's (FIXED_R mode) bar for bar."""
    rng = random.Random(3)
    bars, c = [], 80000
    days = [20200002 + 2 * s for s in range(40)]
    for d in days:
        sb, c = rth_session(d, rng, c)
        bars += sb
    log = run(bars, research=False)
    sg = {(r.split(",")[1], int(r.split(",")[2]), int(r.split(",")[3])): r.split(",") for r in log if r.startswith("SG")}
    # v1 on the same bars expanded to minutes, PDL/PDH from the previous RTH session
    frames, levels, prev = [], {}, None
    for d in days:
        sb = [b for b in bars if b.d8 == d]
        day = f"{str(d)[:4]}-01-{(d - 20200000):02d}" if d - 20200000 <= 28 else None
        ds = pd.Timestamp("2020-01-01") + pd.Timedelta(days=(d - 20200000))
        iso = ds.strftime("%Y-%m-%d")
        rows = []
        for b in sb:
            t0 = pd.Timestamp(f"{iso} 00:00", tz="America/New_York") + pd.Timedelta(minutes=b.t)
            path = [(b.open, b.open, b.open, b.open), (b.open, b.high, b.open, b.open), (b.open, b.open, b.low, b.open),
                    (b.open, max(b.open, b.close), min(b.open, b.close), b.close), (b.close, b.close, b.close, b.close)]
            for n, (o, h, l, cc) in enumerate(path):
                rows.append({"bar_start_et": t0 + pd.Timedelta(minutes=n), "open": o, "high": max(h, o, cc), "low": min(l, o, cc), "close": cc, "volume": 200.0})
        f = pd.DataFrame(rows)
        f["bar_start_utc"] = f.bar_start_et.dt.tz_convert("UTC")
        f["session_end_date"] = iso
        f["selected_contract"] = "NQH0"
        f["instrument"] = "MNQ"
        frames.append(f)
        levels[iso] = {"sell": {"PDL": prev[1]} if prev else {}, "buy": {"PDH": prev[0]} if prev else {}}
        prev = (max(b.high for b in sb), min(b.low for b in sb))
    data = base.MinuteData(pd.concat(frames, ignore_index=True))
    isos = [(pd.Timestamp("2020-01-01") + pd.Timedelta(days=(d - 20200000))).strftime("%Y-%m-%d") for d in days]
    want = {}
    for arm in ("A", "B"):
        rules = v1.SweepIfvgRules.bind(levels)(v1.config(arm, "FIXED_R", 1.5), isos[20:], v1.TICK)
        for i in range(data.n):
            s = rules.on_minute(data.bar(i), lambda *a, **k: None)
            if s:
                d8 = days[isos.index(s["session"])]
                t = int(s["end_minute"]) - 5
                want[(arm, d8, t)] = (s["stop"], s["limit"])
    got = {k: (float(v[6]), float(v[7])) for k, v in sg.items()}
    assert got == want and len(got) > 5


def ov(d8, t, px, roll=0, lo=None, hi=None):
    return X.Bar(d8, t, px, hi if hi is not None else px, lo if lo is not None else px, px, 100.0, roll)


def test_overnight_levels_coverage_taken_and_roll():
    bars, c = [], 80000
    rng = random.Random(1)
    sb, c = rth_session(20200002, rng, c)
    bars += sb
    p = c / 4
    bars += [ov(20200003, 1200 + 5 * k, p, lo=p - 3 if k == 4 else None, hi=p + 4 if k == 7 else None) for k in range(24)]  # Asia
    bars += [ov(20200004, 120 + 5 * k, p, lo=p - 2 if k == 2 else None) for k in range(17)]                               # London thin
    bars += [ov(20200004, 400, p, lo=p - 3.25)]                                                                            # takes Asia low
    sb, _ = rth_session(20200004, rng, c)
    bars += sb
    log = run(bars, research=False)
    ss = [r for r in log if r.startswith("SS,20200004")][0]
    names = ss.split(",")[6]
    assert "ASIA_HIGH" in names and "ASIA_LOW" not in names and "LONDON" not in names
    # a roll change: the previous session's levels are invalid and the session is flagged
    bars2 = [X.Bar(b.d8, b.t, b.open, b.high, b.low, b.close, b.volume, 1 if b.d8 == 20200004 else 0) for b in bars]
    ss2 = [r for r in run(bars2, research=False) if r.startswith("SS,20200004")][0].split(",")
    assert ss2[4] == "1" and "PDL" not in ss2[6]


def test_execution_branches():
    e = X.Engine()
    e.d8 = 1
    e.bars = [(0, 100, 100, 100, 100, 0, 600)]
    k = X.Trk("SO", "A,1,1", 1, 100.25, 98.0, [("R1", 102.5), ("R2", 104.75)])
    e.trk = [k]
    e._manage(X.Bar(1, 605, 100.5, 102.75, 98.0, 102.0, 1, 0))      # THROUGH fill (low <= limit - tick), stop in fill bar -> S
    so = [r for r in e.log if r.startswith("SO")]
    assert so == ["SO,A,1,1,R1,T,605,100.25,S,605,98", "SO,A,1,1,R2,T,605,100.25,S,605,98"]
    e.log.clear()
    k = X.Trk("SO", "A,1,2", 1, 100.25, 98.0, [("R1", 102.5)])
    e.trk = [k]
    e._manage(X.Bar(1, 605, 100.0, 100.5, 99.0, 100.0, 1, 0))       # AT_OPEN, nothing hit
    e._manage(X.Bar(1, 610, 97.0, 97.5, 96.0, 97.0, 1, 0))          # gap below the stop
    assert e.log[-1] == "SO,A,1,2,R1,O,605,100,G,610,97"
    k = X.Trk("SO", "A,1,3", 1, 100.25, 98.0, [("R1", 102.5)])
    e.trk = [k]
    e._manage(X.Bar(1, 605, 101.0, 101.0, 100.5, 101.0, 1, 0))      # opens above, no dip through -> expired
    assert e.log[-1] == "SO,A,1,3,ALL,N,-1,na,,-1,na" and e.trk == []
    k = X.Trk("SO", "A,1,4", 1, 100.25, 98.0, [("R1", 102.5)])
    e.trk = [k]
    e._manage(X.Bar(1, 605, 100.0, 100.0, 100.0, 100.0, 1, 0))
    e._manage(X.Bar(1, 610, 100.0, 102.75, 97.5, 100.0, 1, 0))      # stop and target in one bar -> A (stop)
    assert e.log[-1] == "SO,A,1,4,R1,O,605,100,A,610,98"


def test_streaming_records_never_change_with_later_bars():
    rng = random.Random(9)
    bars, c = [], 80000
    for s in range(30):
        sb, c = rth_session(20200002 + 2 * s, rng, c)
        bars += sb
    e = X.Engine()
    marks = []
    for b in bars:
        e.step(b)
        marks.append(len(e.log))
    full = list(e.log)
    for cut in (1000, 1700, 2200):
        bent = bars[:cut] + [X.Bar(b.d8, b.t, b.open + 50, b.high + 60, b.low + 40, b.close + 50, b.volume, b.roll) for b in bars[cut:]]
        e2 = X.Engine()
        for b in bent:
            e2.step(b)
        assert e2.log[:marks[cut - 1]] == full[:marks[cut - 1]]


def _rows(comments):
    return [{"Type": "Entry long", "Signal": c} for c in comments]


def test_presets_registered_verified_and_guard_safe():
    from src.research import tradingview_presets as P
    guard = ["buy", "sell", "broker", "order", "publish", "delete", "remove layout", "account", "subscription"]
    for pid, session in (("TV-NQ-SX-SELFTEST-v2", "RTH"), ("TV-NQ-SX-CENSUS-5M-v2", "ETH")):
        p = P.get(pid)                                    # source sha and protected windows re-verified
        assert p.kind == "engineering_verification" and p.session == session
        assert not any(w in p.title.lower() or w in p.display_name.lower() for w in guard)
        assert f'strategy("{p.title}"' in p.source.read_text()


def test_selftest_hook(tmp_path, monkeypatch):
    from src.research import sweep_ifvg_tv_hooks as H
    monkeypatch.setattr(H, "OUT", tmp_path)
    ok = H.selftest(_rows(["SXST|R=PASS|X=447|C=447|F=0|G=447|FF=|E"]))
    assert ok["verdict"] == "PARITY_PASS"
    assert H.selftest(_rows(["SXST|R=FAIL|X=447|C=447|F=2|G=447|FF=#3|E"]))["verdict"] == "SELFTEST_FAIL"
    assert H.selftest(_rows([]))["verdict"] == "SELFTEST_MISSING"


def test_census_hook_counts_refuses_outcomes_and_protected(tmp_path, monkeypatch):
    import pytest
    from src.research import sweep_ifvg_tv_hooks as H
    monkeypatch.setattr(H, "OUT", tmp_path)
    recs, n = [], 0
    for k in range(100):
        d = 20120102 + k
        n += 1
        recs.append(f"SX|SS,{d},78,0,0,1,PDL|N={n}|E")
        n += 1
        recs.append(f"SX|SG,B,{d},600,{k},PDL,99,101,NONE,na,1000,3|N={n}|E")
    out = H.census(_rows(recs))
    assert out["verdict"] == "CENSUS_FEASIBLE" and out["reference_signals"] == 100 and out["arms"]["B"]["contracts_at_200_q10_50_90"][1] == 29
    assert H.census(_rows(recs[:100]))["verdict"] == "CENSUS_NO_GO"
    with pytest.raises(ValueError):
        H.census(_rows(recs + [f"SX|SO,B,20120102,1,R15,O,605,100,T,610,101|N={n + 1}|E"]))
    bad = H.census(_rows(recs + [f"SX|SG,B,20230102,600,1,PDL,99,101,NONE,na,1000,3|N={n + 1}|E"]))
    assert bad["verdict"] == "INTEGRITY_FAIL"
    gap = H.census(_rows(recs[:50] + recs[52:]))
    assert gap["integrity"]["missing_seq"] == 2 and gap["verdict"] == "INTEGRITY_FAIL"


def test_window_stability_wait():
    from src.research import tradingview_window_geometry as g
    seq = iter([[(0, 0, 100, 100)], [(0, 0, 120, 100)], [(0, 0, 120, 100)], [(0, 0, 120, 100)], [(0, 0, 120, 100)]])
    out = g.wait_stable(read=lambda: next(seq), sleep=lambda s: None)
    assert out["stable"] is True and out["frame"] == (0, 0, 120, 100) and out["changes"] == 1
    out = g.wait_stable(read=lambda: [], sleep=lambda s: None)
    assert out["stable"] is None                                    # unavailable: fall through to the Operator's guard
    k = iter(range(10 ** 6))
    out = g.wait_stable(read=lambda: [(0, 0, 100 + next(k), 100)], sleep=lambda s: None, timeout=0.05)
    assert out["stable"] is False


def test_run_memory_classifies_the_window_moved_block():
    import re
    from src.research import tradingview_run_memory as m
    text = '{"error": "RuntimeError: {\\"error\\":\\"Original window moved or resized; intervention required\\"}"}'
    assert [s[0] for s in m.SIGNATURES if re.search(s[1], text, re.S)] == ["window_moved_during_run"]


def test_saved_job_auditor_v5_accepts_only_the_jobs_bound_source_and_v31_v33_labels(tmp_path):
    import hashlib
    import json
    from src.research import tradingview_recovery_saved as R
    job = tmp_path / "d48fc7a5100346b59466edfba92eb4b6"
    (job / "actions").mkdir(parents=True)
    src = "//@version=6\n// an earlier pinned version of the census source\n"
    rel = "tradingview/pine/arca_sweep_ifvg_nq5_census_run_v2.pine"
    (job / "registration.json").write_text(json.dumps({"preset": "TV-NQ-SX-CENSUS-5M-v2", "layout_name": "ARCA · Research runs", "script_name": "S"}))
    (job / "tool-bindings.json").write_text(json.dumps({rel: hashlib.sha256(src.encode()).hexdigest()}))
    reqs = [{"operation": "click", "role": "AXButton", "label": "Collapse strategy report"},
            {"operation": "click", "role": "AXButton", "label": "Collapse panel"},
            {"operation": "visual_click", "role": "AXButton", "label": "Change symbol"},
            {"operation": "text", "role": "AXTextArea", "label": R.EDITOR, "text": src}]
    for i, q in enumerate(reqs):
        (job / "actions" / f"request-{1000 + i}.json").write_text(json.dumps(q))
    assert R.account(job)[0] == []
    (job / "actions" / "request-2000.json").write_text(json.dumps({"operation": "text", "role": "AXTextArea", "label": R.EDITOR, "text": src + "x"}))
    (job / "actions" / "request-2001.json").write_text(json.dumps({"operation": "click", "role": "AXButton", "label": "Buy"}))
    probs = R.account(job)[0]
    assert len(probs) == 2 and "unaccounted text" in probs[0] and "'Buy'" in probs[1]


def test_research_presets_are_trials_and_hooks_check_integrity(tmp_path, monkeypatch):
    from src.research import sweep_ifvg_tv_hooks as H
    from src.research import tradingview_presets as P
    for pid in ("TV-NQ-SX-DISC-ARMS-5M-v2", "TV-NQ-SX-DISC-CTRL-5M-v2", "TV-NQ-SX-REPL-ARMS-5M-v2", "TV-NQ-SX-REPL-CTRL-5M-v2"):
        p = P.get(pid)
        assert p.kind == "research_trial" and p.session == "ETH" and "RESEARCH (outcomes" in p.source.read_text()
    monkeypatch.setattr(H, "OUT", tmp_path)
    ok = H.research_export(_rows(["SX|SS,20120103,78,0,0,1,PDL|N=1|E", "SX|SG,B,20120103,600,1,PDL,99,101,IN,104,1000,3|N=2|E",
                                  "SX|SO,B,20120103,1,R15,O,605,100,T,610,104|N=3|E"]), "X", "discovery", "ARMS")
    assert ok["verdict"] == "EXPORT_OK"
    bad = H.research_export(_rows(["SX|CG,B,0,20120103,600,1,99,101,1000|N=1|E"]), "X", "discovery", "ARMS")
    assert bad["verdict"] == "INTEGRITY_FAIL" and bad["foreign_kinds"] == ["CG"]
    late = H.research_export(_rows(["SX|SS,20221101,78,0,0,1,PDL|N=1|E"]), "X", "replication", "ARMS")
    assert late["verdict"] == "INTEGRITY_FAIL" and late["in_protected_window"] == 1
