"""SWEEP-WIDE-LONG v1 analysis: long filter, count check, single-trial decision (synthetic exports)."""
import csv
import importlib.util

spec = importlib.util.spec_from_file_location("swl", "scripts/research/sweep_wide_long_analyse.py")
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

ROW = ("W|d8={d}|dir={dr}|j=4|htf=1|st=OK|en=100|sp5=95|sp10=90|rk5=5|rk10=10|best=12|tn=100"
       "|r1={r1}|r2=0.1|r3=0.2|r4=0.1|t1=0|t2=0|t3=0|t4=0|w1=T|w2=C|w3=C|w4=C")


def _write(path, rows):
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["Trade #", "Type", "Signal"])
        w.writeheader()
        for k, c in enumerate(rows, 1):
            w.writerow({"Trade #": k, "Type": "Entry long", "Signal": c})
            w.writerow({"Trade #": k, "Type": "Exit long", "Signal": "M_EXIT"})


def test_window_filter_and_outcome_blind_count(tmp_path):
    _write(tmp_path / "nq.csv", [ROW.format(d=20210105, dr=1, r1=0.5), ROW.format(d=20201230, dr=1, r1=0.5), ROW.format(d=20210106, dr=-1, r1=0.5)])
    _write(tmp_path / "es.csv", [ROW.format(d=20221031, dr=1, r1=0.5)])
    ev = A.load(tmp_path / "nq.csv", tmp_path / "es.csv")
    assert len(ev) == 3 and A.long_count(ev) == 2


def test_decision_uses_longs_and_the_single_trial(tmp_path):
    rows = [ROW.format(d=20210105 + (k % 20), dr=1, r1=0.6 + (k % 3) * 0.1) for k in range(120)]
    rows += [ROW.format(d=20210105, dr=-1, r1=-1.0) for _ in range(50)]
    _write(tmp_path / "nq.csv", rows)
    _write(tmp_path / "es.csv", [ROW.format(d=20210110, dr=1, r1=0.7)])
    ev = A.load(tmp_path / "nq.csv", tmp_path / "es.csv")
    d = A.decide(ev)
    assert d["n"] == 121 and d["net_R"] > 0.6 and d["pass"] is True          # shorts (-1R) are not in the decision
    assert d["net_R_95ci"][0] < d["net_R"] < d["net_R_95ci"][1]
    r = A.report_only(ev)
    assert r["shorts_all_trials"]["trials"]["S05_2R"]["n"] == 50
