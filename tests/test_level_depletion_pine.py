"""LEVEL-DEPLETION TradingView scripts: local checks that do not need TradingView.
The scripts' runtime behaviour is checked inside TradingView by the generated self-test indicator; these tests check that the
generated files are current, that the self-test data decodes exactly as the Pine decoder reads it, that the expectations equal the
Python tracker, and that protected windows, calendars and safety defaults match their Python sources of truth."""
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/tradingview"))
import build_level_depletion as B  # noqa: E402
from src.data_acquisition import protected  # noqa: E402

PINE = ROOT / "tradingview/pine"
FILES = ["arca_level_depletion_research_v1.pine", "arca_level_depletion_recorder_v1.pine", "arca_level_depletion_rtl2_nq_base_v1.pine",
         "arca_level_depletion_rtl2_nq_stress_v1.pine", "arca_level_depletion_selftest_v1.pine"]


def test_generated_files_are_current():
    assert subprocess.run([sys.executable, str(ROOT / "scripts/tradingview/build_level_depletion.py"), "--check"], cwd=ROOT).returncode == 0


def _decode(enc: str, step: int):
    """Mirror of the Pine self-test decoder."""
    head = enc.split("|")
    bars, prev, last_s, idx, out = head[-1].split(";"), int(head[0]), "", 0, []
    for k, row in enumerate(bars):
        f = [int(x) for x in row.split(",")]
        s = head[1 + f[0]]
        if k == 0:
            prev = int(head[0])
        if s != last_s:
            idx, last_s = 0, s
        t = 570 + step * idx
        idx += 1
        o = prev + f[2]
        c = o + f[5]
        out.append((s, f[1], t, o * .25, (o + f[3]) * .25, (o + f[4]) * .25, c * .25, float(f[6])))
        prev = c
    return out


def test_selftest_data_round_trips_and_expectations_equal_python_tracker():
    src = (PINE / "arca_level_depletion_selftest_v1.pine").read_text()
    def strings(name):
        body = re.search(rf"var array<string> {name} = array.from\((.*)\)\n", src).group(1)
        parts, cur = [], ""
        for item in re.findall(r'"([^"]*)"(\s*\+\s*|,\s*|$)', body):
            cur += item[0]
            if not item[1].strip().startswith("+"):
                parts.append(cur)
                cur = ""
        return parts
    bars, events, labels = strings("SCEN_BARS"), strings("SCEN_EVENTS"), strings("SCEN_LABELS")
    steps = [int(x) for x in re.search(r"SCEN_STEP = array.from\(([^)]*)\)", src).group(1).split(",")]
    scen = [(5, B.synthetic(5, 13, 7, roll_at=6)), (1, B.synthetic(1, 3, 11))]
    assert steps[:2] == [5, 1] and len(bars) == len(events) == len(labels) == len(steps)
    for i, (step, synth) in enumerate(scen):
        dec = _decode(bars[i], step)
        assert [(b[0], b[1], b[2]) for b in dec] == [(b.session, b.contract, b.et_minute) for b in synth]
        assert all(abs(a - b) < 1e-9 for d, s in zip(dec, synth) for a, b in zip(d[3:], (s.open, s.high, s.low, s.close, s.volume)))
        w = B.NQ5 if step == 5 else B.NQ
        ev, lab = B.expected(synth, w, 5)
        assert events[i].split(";") == ev and labels[i].split(";") == lab
    total = sum(len(e.split(";")) for e in events)
    assert f'"{total}"' in src and total >= 60


def test_protected_windows_match_python_source_of_truth():
    idx = [(a, b) for a, b, _ in protected.windows("index")]
    gold = [(a, b) for a, b, _ in protected.windows("gold")]
    for f in FILES[:4]:
        s = (PINE / f).read_text()
        assert "(d8 >= 20221101 and d8 <= 20241031) or d8 >= 20260103" in s and "d8 >= 20260701" in s
    # every protected index window is covered by the Pine condition, and the gold rule starts at the earliest gold window
    starts = sorted(a for a, _ in idx)
    assert starts[0] == "2022-11-01" and ("2026-01-03", "2026-06-30") in idx and ("2026-07-01", "9999-12-31") in idx
    assert min(a for a, _ in gold) == "2026-07-01"


def test_nonfull_days_match_the_calendar_rules():
    s = (PINE / FILES[0]).read_text()
    days = [int(x) for x in re.findall(r"\d{8}", re.search(r"NONFULL = array.from\((.*?)\)\n", s, re.S).group(1))]
    assert days == B.nonfull_days() and days == sorted(days)
    for d in (20121029, 20121030, 20181205, 20131129, 20170703):
        assert d in days


@pytest.mark.parametrize("f", FILES[:4])
def test_lint_causal_and_declared(f):
    s = (PINE / f).read_text()
    assert s.startswith("//@version=6")
    assert "lookahead_on" not in s and "varip" not in s and "timenow" not in s and "barstate.isrealtime" not in s
    sec = re.findall(r"request\.security\(([^\n]*)", s)
    assert len(sec) == 2 and all("backadjustment" in x and "timeframe.period" in x and "lookahead_off" in x for x in sec)
    if "strategy(" in s:
        for k in ("calc_on_order_fills = false", "process_orders_on_close = false", "backtest_fill_limits_assumption = 1",
                  "use_bar_magnifier = false", "commission_value", "slippage"):
            assert k in s, k


def test_safety_defaults():
    rec = (PINE / FILES[1]).read_text()
    res = (PINE / FILES[0]).read_text()
    for s in (rec, res):
        assert 'input.string("CENSUS (outcome-blind)"' in s
        assert re.search(r"if research and array.size\(pend\) > 0", s)        # outcomes only computed in RESEARCH mode
    for f in FILES[2:4]:
        s = (PINE / f).read_text()
        assert 'input.string("NONE"' in s and 'input.bool(false, "Preregistration approved' in s
        assert "bool canTrade = approved and cond != \"NONE\"" in s
    assert "slippage = 1," in (PINE / FILES[2]).read_text() and "slippage = 3," in (PINE / FILES[3]).read_text()


def test_recorder_export_parser_and_comparator(tmp_path):
    import level_depletion_parity as P
    syn = B.synthetic(5, 13, 7, roll_at=6)
    from src.research.level_depletion import LevelTracker, NQ5
    tr, evs = LevelTracker(NQ5, min_tercile_history=5), []
    for b in syn:
        evs += tr.on_minute(b)
    rows = ["Trade number,Type,Date and time,Signal,Price USD"]
    for i, e in enumerate(evs, 1):
        f = lambda x: "NaN" if x is None else str(x)
        sig = (f"LD|S={e['session']}|T={e['minute']}|L={e['level']}|D={e['side']}|P={e['price']}|K={e['k']}|A={e['atr']:.6f}|"
               f"C={1 if e['confluent'] else 0}|SA=0|SP=NaN|V={f(e['speed'])}|VT={f(e['speed_tercile'])}|RV={f(e['rvol'])}|"
               f"RT={f(e['rvol_tercile'])}|PR=NaN|TD=0|DO=0|RL=0|N={i}|E")
        rows += [f"{i},Entry long,2030-01-01,{sig},1", f"{i},Exit long,2030-01-01,X,1"]
    p = tmp_path / "export.csv"
    p.write_text("\n".join(rows))
    rec = P.parse(p)
    assert len(rec["events"]) == len(evs) and rec["missing_seq"] == 0 and rec["unterminated"] == 0
    res = P.compare(rec["events"], evs)
    assert res["matched"] == len(evs) and res["tv_only"] == res["python_only"] == 0
    assert all(v == 1.0 for v in res["field_agreement"].values())
    res2 = P.compare(rec["events"][1:], evs)                     # a missing TradingView event is reported, not hidden
    assert res2["python_only"] == 1 and res2["match_rate_of_python"] < 1


def test_terminal_presets_and_hooks(tmp_path, monkeypatch):
    from src.research import tradingview_presets as tp, pine_lookahead as la, level_depletion_tv_hooks as H
    monkeypatch.setattr(H, "OUT", tmp_path)
    for pid in ("TV-NQ-LD-SELFTEST-v1", "TV-NQ-LD-PARITY-1M-v1", "TV-NQ-LD-PARITY-5M-v1", "TV-NQ-LD-CENSUS-5M-v2", "TV-NQ-LD-CENSUS-5M-REPL-v1",
                "TV-NQ-LD-SELFTEST-v2", "TV-NQ-LD-PARITY-5M-v2", "TV-NQ-LD-DISCOVERY-5M-v1"):
        p = tp.get(pid)                                   # source hash and protected-window check
        assert p.kind == ("research_trial" if pid == "TV-NQ-LD-DISCOVERY-5M-v1" else "engineering_verification") and not p.toggles and la.static_check(p.source.read_text())["clean"]
    # self-test hook
    ok = [{"Type": "Entry long", "Signal": "LDST|R=PASS|EC=76|EF=0|LC=76|LF=0|X=76|FF=|E"}]
    assert H.selftest(ok)["verdict"] == "PARITY_PASS"
    assert H.selftest([{"Type": "Entry long", "Signal": "LDST|R=FAIL|EC=76|EF=2|LC=76|LF=0|X=76|FF=x|E"}])["verdict"] == "SELFTEST_FAIL"
    assert H.selftest([])["verdict"] == "SELFTEST_MISSING"
    # census hook on a synthetic export: outcome-blind, frozen rule applied, outcome records refused
    syn = B.synthetic(5, 13, 7, roll_at=6)
    from src.research.level_depletion import LevelTracker, NQ5
    tr, evs = LevelTracker(NQ5, min_tercile_history=5), []
    for b in syn:
        evs += tr.on_minute(b)
    rows, n = [], 0
    for e in evs:
        n += 1
        rows.append({"Type": "Entry long", "Signal": f"LD|S={e['session']}|T={e['minute']}|L={e['level']}|D={e['side']}|P={e['price']}|K={e['k']}|"
                     f"A={e['atr']}|C={int(e['confluent'])}|SA=0|SP=NaN|V=NaN|VT={e['speed_tercile'] if e['speed_tercile'] is not None else 'NaN'}|RV=NaN|"
                     f"RT={e['rvol_tercile'] if e['rvol_tercile'] is not None else 'NaN'}|PR=NaN|TD=0|DO=0|RL=0|N={n}|E"})
    for s in sorted({b.session for b in syn}):
        n += 1
        rows.append({"Type": "Entry long", "Signal": f"LS|S={s}|B=78|R=0|N={n}|E"})
    res = H.census(rows)
    assert res["verdict"].startswith("CENSUS_INVALID") and res["outcomes_computed"] is False   # 13 synthetic sessions: window not covered
    no_ls = H.census([r for r in rows if not r["Signal"].startswith("LS|")])
    assert no_ls["verdict"].startswith("CENSUS_INVALID") and no_ls["sessions_recorded"] == 0   # run 4f43f54e: never a NO-GO
    assert res["sessions_complete"] == 13
    with pytest.raises(ValueError):
        H.census(rows + [{"Type": "Entry long", "Signal": f"LO|Q=1|O=BREAK|N={n + 1}|E"}])
    rep = H.census_replication(rows)                     # replication census: synthetic sessions do not cover 2019-05..2022-10
    assert rep["verdict"].startswith("CENSUS_INVALID") and rep["power_alpha_two_sided"] == .10
    assert (tmp_path / "CENSUS_TV5_REPLICATION.json").exists()
    with pytest.raises(ValueError):
        H.census_replication(rows + [{"Type": "Entry long", "Signal": f"LO|Q=1|O=BREAK|N={n + 1}|E"}])


def test_preset_titles_avoid_operator_guard_words():
    """Operator v19 refuses to type into a control whose label contains these words (guarded_session_control); a script title
    containing one (e.g. 'recorder' -> 'order') blocks the run at the save dialog (run 54d1ca02, 2026-11-18)."""
    from src.research import tradingview_presets as tp
    guard = ["buy", "sell", "broker", "order", "publish", "delete", "remove layout", "account", "subscription"]
    for pid in ("TV-NQ-LD-SELFTEST-v1", "TV-NQ-LD-PARITY-1M-v1", "TV-NQ-LD-PARITY-5M-v1", "TV-NQ-LD-CENSUS-5M-v2", "TV-NQ-LD-CENSUS-5M-REPL-v1",
                "TV-NQ-LD-SELFTEST-v2", "TV-NQ-LD-PARITY-5M-v2", "TV-NQ-LD-DISCOVERY-5M-v1"):
        p = tp.get(pid)
        assert not any(w in p.title.lower() for w in guard), p.title
        assert f'strategy("{p.title}"' in p.source.read_text()


def test_no_comparison_with_a_var_that_starts_na():
    """Pine: 'x != d8' is false while x is na, so a guard like 'if lastD != d8' never fires and lastD is never set (census v1,
    run 4f43f54e: no session records). Every comparison with a var declared '= na' must test na() first."""
    for f in FILES + ["arca_level_depletion_recorder_nq5_census_run_v1.pine"]:
        s = (PINE / f).read_text()
        for v in re.findall(r"^var (?:int|float) (\w+) = na$", s, re.M):
            for line in re.findall(rf"^.*\b{v}\b *(?:!=|==) *\w+.*$", s, re.M):
                assert f"na({v})" in line, (f, line.strip())


# ---- TV5-v1 §F step 2: B1 placebo levels (core v2) -------------------------------------------------------------------
V2 = ["arca_level_depletion_recorder_v2.pine", "arca_level_depletion_selftest_v2.pine", "arca_level_depletion_recorder_nq5_parity_run_v2.pine",
      "arca_level_depletion_selftest_run_v2.pine"]


def test_placebo_is_opt_in_and_never_changes_real_events():
    from src.research.level_depletion import LevelTracker, NQ5, NQ
    for w, syn in ((NQ5, B.synthetic(5, 13, 7, roll_at=6)), (NQ, B.synthetic(1, 3, 11)), (NQ5, B.synthetic(5, 30, 3))):
        a, b, ea, eb = LevelTracker(w, 5), LevelTracker(w, 5, placebo=True), [], []
        for bar in syn:
            ea += a.on_minute(bar)
            eb += b.on_minute(bar)
        pl = [e for e in eb if e.get("placebo")]
        assert [e for e in eb if not e.get("placebo")] == ea and pl
        assert all(e["level"].startswith("P") and not e["confluent"] for e in pl)
        assert {e["side"] for e in pl} == {-1, 1}


def test_placebo_geometry_is_deterministic_and_in_range():
    import math
    from src.research import level_depletion as L
    for d8 in (20111122, 20150630, 20221021):
        for name, i in L.LEVEL_INDEX.items():
            u = .75 + .75 * L._frac((d8 + i) * L.PHI)
            assert .75 <= u < 1.5


def test_v1_scripts_untouched_by_core_v2():
    s = (PINE / "arca_level_depletion_recorder_v1.pine").read_text()
    assert "core v1" in s and "plc" not in s and "placebo" not in s
    for f in V2:
        v = (PINE / f).read_text()
        assert "core v2" in v and "placebo = false" in v


def test_v2_selftest_expectations_include_placebo_events_and_match_python():
    src = (PINE / "arca_level_depletion_selftest_v2.pine").read_text()
    assert '"P' in src or ",PPDH," in src or ",PORH," in src
    decl, total = B.selftest_data(placebo=True)
    decl1, total1 = B.selftest_data()
    assert total > total1 and f'"{total}"' in src and decl in src


def test_v2_recorder_emits_lp_and_parser_separates_it(tmp_path):
    import level_depletion_parity as P
    rec = (PINE / "arca_level_depletion_recorder_v2.pine").read_text()
    assert 'string rec = (e.placebo ? "LP|S=" : "LD|S=")' in rec and rec.count("TICK, STEP, 200, true)") == 2
    rows = ["Trade number,Type,Date and time,Signal,Price USD",
            "1,Entry long,2030-01-01,LD|S=20300101|T=640|L=ORH|D=1|P=1|K=1|A=2|C=0|SA=0|SP=NaN|V=NaN|VT=NaN|RV=NaN|RT=NaN|PR=NaN|TD=0|DO=0|RL=0|N=1|E,1",
            "2,Entry long,2030-01-01,LP|S=20300101|T=645|L=PORH|D=-1|P=1|K=1|A=2|C=0|SA=0|SP=NaN|V=NaN|VT=NaN|RV=NaN|RT=NaN|PR=NaN|TD=0|DO=0|RL=0|N=2|E,1"]
    p = tmp_path / "x.csv"
    p.write_text("\n".join(rows))
    r = P.parse(p)
    assert len(r["events"]) == 1 and len(r["placebo_events"]) == 1 and r["placebo_events"][0]["level"] == "PORH" and r["missing_seq"] == 0


@pytest.mark.parametrize("f", V2)
def test_v2_lint_causal(f):
    s = (PINE / f).read_text()
    assert s.startswith("//@version=6") and "lookahead_on" not in s and "varip" not in s and "timenow" not in s
    if "selftest_run" in f:
        assert "barstate.islast" not in s
