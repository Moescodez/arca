"""Workflow hooks for the LEVEL-DEPLETION TradingView presets (terminal bot: src/research/tradingview_workflow.Session.parity).

Each preset names a thin module (ld_tv_*_hook) that calls one function here. All are outcome-blind: an export containing outcome
records (LO|) is refused. None is a trial. Acceptance rules were fixed before any export
(docs/research/level_depletion/tradingview/TRADINGVIEW_PACKAGE.md §D; FEASIBILITY_RULES_FROZEN.md).
"""
from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/level_depletion_tv_v1"
_spec = importlib.util.spec_from_file_location("level_depletion_parity", ROOT / "scripts/tradingview/level_depletion_parity.py")
LDP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(LDP)

BASE_KEYS = {"matched_sessions": None, "causal_problems": []}
PARITY_RULE = {"event_match_of_python": .90, "k_agreement": .95, "atr_within_2pct": .90}


def _records(rows: list[dict]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "export.csv"
        with path.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["Trade number", "Type", "Signal"])
            w.writeheader()
            w.writerows(rows)
        return LDP.parse(path)


def _write(name: str, out: dict) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(out, indent=1, default=str))
    return out


def selftest(rows: list[dict], out_name: str = "SELFTEST.json") -> dict:
    recs = [r.get("Signal", "") for r in rows if r.get("Type", "").lower().startswith("entry") and r.get("Signal", "").startswith("LDST|")]
    if len(recs) != 1:
        return _write(out_name, {**BASE_KEYS, "verdict": "SELFTEST_MISSING", "reference_signals": None, "exact": 0, "missing": [], "extra": [],
                                        "note": f"{len(recs)} self-test records in the export (expected 1); the run did not finish its scenarios"})
    kv = dict(x.split("=", 1) for x in recs[0].split("|")[1:] if "=" in x)
    ok = kv.get("R") == "PASS" and kv.get("EF") == "0" and kv.get("LF") == "0" and kv.get("EC") == kv.get("X")
    return _write(out_name, {**BASE_KEYS, "verdict": "PARITY_PASS" if ok else "SELFTEST_FAIL", "reference_signals": int(kv.get("X", 0)),
                                    "exact": int(kv.get("EC", 0)) - int(kv.get("EF", 0)), "missing": [], "extra": [],
                                    "events_checked": kv.get("EC"), "events_failed": kv.get("EF"), "labels_checked": kv.get("LC"),
                                    "labels_failed": kv.get("LF"), "first_failure": kv.get("FF")})


def parity(rows: list[dict], step: int, placebo: bool = False) -> dict:
    rec = _records(rows)
    if rec["outcomes"]:
        raise ValueError("refused: outcome records in a parity export (the recorder must run in CENSUS mode)")
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import diagnose_htf_study as D
    _, minute = D.load_market("NQ")
    py = LDP.python_events(minute, step, "2025-03-17", "2026-01-02", placebo=placebo)
    res = LDP.compare(rec["events"], [e for e in py if not e.get("placebo")])
    f = res["field_agreement"]
    ok = (res["match_rate_of_python"] >= PARITY_RULE["event_match_of_python"] and f.get("k", 0) >= PARITY_RULE["k_agreement"]
          and f.get("atr_within_2pct", 0) >= PARITY_RULE["atr_within_2pct"])
    integ = {k: rec[k] for k in ("unterminated", "missing_seq", "dup_seq")}
    clean = not any(integ.values())
    pres = None
    if placebo:      # TV5-v1 §F step 2: placebo levels must meet the same parity rule as real levels
        pres = LDP.compare(rec["placebo_events"], [e for e in py if e.get("placebo")])
        pf = pres["field_agreement"]
        ok = ok and bool(rec["placebo_events"]) and pres["match_rate_of_python"] >= PARITY_RULE["event_match_of_python"] and \
            pf.get("k", 0) >= PARITY_RULE["k_agreement"] and pf.get("atr_within_2pct", 0) >= PARITY_RULE["atr_within_2pct"]
    out = {**BASE_KEYS, "verdict": "PARITY_PASS" if ok and clean else ("INTEGRITY_FAIL" if not clean else "DIFFERENCES"),
           "reference_signals": res["python_events"], "tradingview_signals": res["tv_events"], "exact": res["matched"],
           "missing": [list(k) for k in res["examples_python_only"]], "extra": [list(k) for k in res["examples_tv_only"]],
           "agreement": res["match_rate_of_python"], "rule": PARITY_RULE, "integrity": integ, "detail": res, "bars_minutes": step,
           **({"placebo_detail": pres, "placebo_tradingview": len(rec["placebo_events"])} if placebo else {})}
    return _write(f"PARITY_{step}m{'_v2' if placebo else ''}.json", out)


def census(rows: list[dict], step: int = 5, expected_bars: int = 78, *, window=("20111231", "20181201"), alpha: float = .05 / 3,
           min_complete: int = 1000, out_name: str = "CENSUS_TV5.json", sample: str = "") -> dict:
    """Outcome-blind census of the TradingView 5-minute sample under the FROZEN v2 power rule (unchanged): per NQ test,
    power >= 0.80 at +7.5 pp, two-sided alpha 0.05/3, p0 0.45, 0.85 resolved, ICC_y 0.2, deff = 1 + (m - 1) x 0.2 x rho_x."""
    from src.research.event_study import inference, power as P
    rec = _records(rows)
    if rec["outcomes"]:
        raise ValueError("refused: outcome records in a census export (the recorder must run in CENSUS mode)")
    complete = {s["session"] for s in rec["sessions"] if s["bars"] == expected_bars}
    variants = {}
    for label, keep in (("complete_sessions (primary, mirrors ARCA admission)", lambda e: e["session"] in complete),
                        ("all_sessions (sensitivity)", lambda e: True)):
        prim = [e for e in rec["events"] if not e["confluent"] and keep(e)]
        tests = {}
        for name, (tr, co) in {"H1": (lambda e: e["k"] >= 3, lambda e: e["k"] == 1),
                               "H2": (lambda e: e["speed_tercile"] == 2, lambda e: e["speed_tercile"] == 0),
                               "H3": (lambda e: e["rvol_tercile"] == 2, lambda e: e["rvol_tercile"] == 0)}.items():
            g = [e for e in prim if tr(e) or co(e)]
            x = np.array([1.0 if tr(e) else 0.0 for e in g])
            s = np.array([e["session"] for e in g])
            n1, n0 = int(x.sum()), int(len(x) - x.sum())
            per = Counter(s)
            m = float(np.mean(list(per.values()))) if per else 0.0
            rho = inference.icc_binary(x, s) if len(g) > 2 else 0.0
            deff = 1 + max(m - 1, 0) * 0.2 * rho
            pw = P.power_two_proportions(.45, .525, n0 * .85, n1 * .85, alpha=alpha, deff=deff) if n0 and n1 else 0.0
            tests[name] = {"treated": n1, "comparison": n0, "sessions": len(per), "m": round(m, 3), "rho_x": round(rho, 4),
                           "design_effect": round(deff, 4), "power_at_7_5pp": round(pw, 4), "passes_frozen_rule": bool(pw >= .80),
                           "mdd_pp_80": round(100 * P.minimum_detectable_difference(.45, n0 * .85, n1 * .85, alpha=alpha, deff=deff), 2) if n0 and n1 else None}
        variants[label] = {"sessions": len({e["session"] for e in prim}), "primary_events": len(prim),
                           "touch_ordinal": dict(sorted(Counter(min(e["k"], 5) for e in prim).items())), "tests": tests}
    primary = variants["complete_sessions (primary, mirrors ARCA admission)"]["tests"]
    kept = [k for k, v in primary.items() if v["passes_frozen_rule"]]
    sess_dates = sorted(s["session"] for s in rec["sessions"])
    # Census v1 (run 4f43f54e) wrote no session records, so the primary variant was empty and "NO-GO" was an artefact.
    # A power verdict needs session records covering the whole window; otherwise the run is invalid, not a result.
    covered = bool(sess_dates) and sess_dates[0] <= window[0] and sess_dates[-1] >= window[1] and len(complete) >= min_complete
    verdict = ("FEASIBLE" if kept else "NO-GO (UNDERPOWERED)") if covered else "CENSUS_INVALID (session records missing or window not covered)"
    out = {**BASE_KEYS, "verdict": verdict, "reference_signals": None, "exact": len(rec["events"]),
           "missing": [], "extra": [], "data_source": sample or "TradingView CME_MINI:NQ1! 5-minute RTH (changed from the frozen 1-minute Databento sample)",
           "power_alpha_two_sided": alpha,
           "first_session": sess_dates[0] if sess_dates else None, "last_session": sess_dates[-1] if sess_dates else None,
           "sessions_recorded": len(sess_dates), "sessions_complete": len(complete), "integrity": {k: rec[k] for k in ("unterminated", "missing_seq", "dup_seq")},
           "nq_tests_kept": kept, "variants": variants, "outcomes_computed": False}
    return _write(out_name, out)


def census_replication(rows: list[dict]) -> dict:
    """LEVEL-DEPLETION-TV5-v1 §F step 1: outcome-blind replication census, NQ 5-minute 2019-05-06..2022-10-21. Same counting as
    census v2; power at +7.5 pp for the replication's one-sided alpha 0.05 (= two-sided 0.10). Below 0.80 a test's replication
    is labelled UNDERPOWERED (it may still go to forward validation), decided before any outcome is read."""
    r = census(rows, window=("20190531", "20221001"), alpha=.10, min_complete=700, out_name="CENSUS_TV5_REPLICATION.json",
               sample="TradingView CME_MINI:NQ1! 5-minute RTH 2019-05-06..2022-10-21 (TV5-v1 replication; exposed data)")
    if r["verdict"].startswith("CENSUS_INVALID"):
        return r
    tests = r["variants"]["complete_sessions (primary, mirrors ARCA admission)"]["tests"]
    r["replication_power"] = {k: ("POWERED" if v["passes_frozen_rule"] else "UNDERPOWERED") for k, v in tests.items()}
    r["verdict"] = "REPLICATION_CENSUS_DONE"
    return _write("CENSUS_TV5_REPLICATION.json", r)


def discovery_export_check(rows: list[dict]) -> dict:
    """TV-NQ-LD-DISCOVERY-5M-v1 (research trial): integrity and counts only. The statistics run once, separately, in
    scripts/research/level_depletion_tv5_discovery.py --discover, which refuses unless the trial is registered."""
    rec = _records(rows)
    integ = {k: rec[k] for k in ("unterminated", "missing_seq", "dup_seq")}
    ok = bool(rec["events"]) and bool(rec["placebo_events"]) and bool(rec["outcomes"]) and bool(rec["sessions"]) and not any(integ.values())
    out = {**BASE_KEYS, "verdict": "DISCOVERY_EXPORT_OK" if ok else "DISCOVERY_EXPORT_INVALID", "reference_signals": None,
           "exact": len(rec["events"]), "missing": [], "extra": [], "real_events": len(rec["events"]), "placebo_events": len(rec["placebo_events"]),
           "outcome_records": len(rec["outcomes"]), "session_records": len(rec["sessions"]), "integrity": integ,
           "statistics_computed": False}
    d = ROOT / "reports/research/level_depletion_tv5_v1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "DISCOVERY_EXPORT_CHECK.json").write_text(json.dumps(out, indent=1))
    return out
