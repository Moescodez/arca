"""TREND-PORTFOLIO v1 engine: recorder mirror, signals, sizing, costs, twins (synthetic data only)."""
import math

from src.research import trend_portfolio as T


def _days(n_months=3, start=(1988, 1), adj0=100.0, step=0.5, roll_on=()):
    out, y, m, a, off = [], start[0], start[1], adj0, 2.0
    for _ in range(n_months):
        for d in range(1, 21):
            d8 = y * 10000 + m * 100 + d
            a += step
            if d8 in roll_on:
                off += 1.0
            out.append((d8, a, a + off))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def test_monthly_from_daily_snapshot_and_rolls():
    days = _days(3, roll_on=(19880205, 19880301))
    rec = T.monthly_from_daily(days)
    assert [r["ym"] for r in rec] == [198802, 198803]
    feb, mar = rec
    assert feb["me"] == 100 + 20 * 0.5 and feb["ex"] == feb["me"] + 0.5 and feb["nd"] == 20
    assert feb["rl"] == 0 and mar["rl"] == 2          # 02-05 and the 03-01 roll (on the execution day) fall in March's span
    assert feb["sd"] is None and mar["sd"] is None     # fewer than 60 changes so far


def test_ewma_ready_after_60_changes():
    rec = T.monthly_from_daily(_days(5))
    assert rec[-1]["sd"] is not None and math.isclose(rec[-1]["sd"], 0.5)


def _data(trend=+1.0, months=30, syms=("GC1!", "CL1!")):
    data = {}
    for k, s in enumerate(syms):
        d = {}
        for i, ym in enumerate(T._months(199001, T._shift(199001, -(months - 1)))):
            px = 1000 + trend * 10 * i + (5 if i % 2 else 0)
            d[ym] = {"me": px, "ex": px + trend * 1, "sd": 2.0, "rl": 1 if i % 3 == 0 else 0, "nd": 20}
        data[s] = d
    return data


def test_signals_follow_trend_and_need_12_months():
    data = _data(+1.0)
    months = T._months(199001, 199112)
    sig = T.signals(data, months)
    assert sig["T2"][199001] == {} and sig["T2"][199101] == {"GC1!": 1.0, "CL1!": 1.0}
    assert set(sig["T1"][199101].values()) <= {1.0, 1 / 3}


def test_run_profits_in_a_trend_and_charges_costs():
    data = _data(+1.0)
    months = T._months(199101, 199206)
    sig = T.signals(data, months)["T2"]
    r = T.run(data, sig, months)
    gross = sum(x["gross"] for x in r["months"]); cost = sum(x["cost"] for x in r["months"])
    assert gross > 0 and cost > 0
    s = T.run(data, sig, months, cost_mult=2.0)
    assert math.isclose(sum(x["cost"] for x in s["months"]), 2 * cost)
    short = {ym: {k: -v for k, v in d.items()} for ym, d in sig.items()}
    assert sum(x["gross"] for x in T.run(data, short, months)["months"]) < 0


def test_twins_and_evaluate_shape():
    data = _data(+1.0, months=48)
    out = T.evaluate(data, 199101, 199312, n_twins=50)
    assert set(out["trials"]) == {"T1", "T2"} and out["trials"]["T2"]["p_twins"] <= 1
    assert "metals" in out["trials"]["T1"]["by_group"]


def test_integer_micro_feasibility_rounds():
    data = _data(+1.0)
    months = T._months(199101, 199206)
    sig = T.signals(data, months)["T2"]
    f = T.feasibility(data, sig, months, capitals=(10000,))
    assert "$10000" in f and f["$10000"]["zero_rounded_share"] is not None


def test_parse_markers():
    rows = [{"Trade #": "1", "Type": "Entry long", "Signal": "M|GC1!|199002|400.5|401|3.2|1|20"},
            {"Trade #": "1", "Type": "Exit long", "Signal": "Close"},
            {"Trade #": "2", "Type": "Entry long", "Signal": "M|CL1!|199002|20|20.1|na|0|19"},
            {"Trade #": "2", "Type": "Exit long", "Signal": "Close"}]
    d = T.parse_markers(rows)
    assert d["GC1!"][199002]["sd"] == 3.2 and d["CL1!"][199002]["sd"] is None


def test_analysis_load_checks_groups_and_coverage(tmp_path):
    import csv
    import importlib.util
    spec = importlib.util.spec_from_file_location("tpa", "scripts/research/trend_portfolio_analyse.py")
    A = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(A)

    def w(path, lines):
        with path.open("w", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=["Trade #", "Type", "Signal"])
            wr.writeheader()
            for k, c in enumerate(lines, 1):
                wr.writerow({"Trade #": k, "Type": "Entry long", "Signal": c})
                wr.writerow({"Trade #": k, "Type": "Exit long", "Signal": "Close"})
    w(tmp_path / "a.csv", ["M|ZN1!|199001|100|100.5|0.4|1|21", "M|ZN1!|199002|101|101.2|0.4|0|19"])
    w(tmp_path / "b.csv", ["M|GC1!|199001|400|401|3|1|21"])
    d = A.load(tmp_path / "a.csv", tmp_path / "b.csv")
    assert set(d) == {"ZN1!", "GC1!"}
    assert A.coverage(d, 199001, 199002) == {"GC1!": 1, "ZN1!": 2}
    w(tmp_path / "bad.csv", ["M|GC1!|199001|400|401|3|1|21"])
    import pytest
    with pytest.raises(SystemExit):
        A.load(tmp_path / "bad.csv", tmp_path / "b.csv")
