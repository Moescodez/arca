#!/usr/bin/env python3
"""Supplementary audit checks for TF-MNQ-C1-INDEPENDENT-02, requested by an external audit (2026-11-10).

Writes reports/research/c1_hist_b_v1/AUDIT_CHECKS.json. Each check recomputes from the journals, the reports and the
bound bars, with its own arithmetic, and compares:
1. control draws: the UNWRAPPED pinned C1RandomControl is replayed over the bound bars; every signal it returns (the
   only thing that can trade) must equal the control journal's traded and warm-up signals, and attempt 1's partial
   control journal must equal the final journal event for event up to its crash (binding field excluded);
2. account-floor refusals: every RISK_OR_LIQUIDITY_CAP decision of the frozen account layer is recomputed from the
   arm's own closed trades (P&L, session start, end-of-day trailing floor) and the frozen sizing formula;
3. risk denominators and costs: every trade's fee is $1.22 a contract and its net R uses the registered denominator
   (|fill - stop| + slippage ticks) x $0.50 x quantity + fees;
4. H1, H2, H3: point estimates and bootstrap bounds recomputed by a separate implementation of the registered
   procedures (same seeds), compared with evaluation.json.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b_audit_checks.py
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

_spec = importlib.util.spec_from_file_location("c1_hist_b_cli", ROOT / "scripts/research/c1_hist_b.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

from src.paper_execution.c1_random_control import C1RandomControl  # noqa: E402
from src.paper_execution.runner import minute_frame  # noqa: E402
from src.research import c1_hist_b as B  # noqa: E402

RUNS = cli.OUT / "runs"
ATTEMPT1 = cli.OUT / "runs_attempt1_failed"
KEYS = ("session", "signal_time", "direction", "stop", "limit", "matched_signal_time", "signal_close")


def journal(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def control_draws(spec, binding, cal) -> dict:
    raw = B.load_raw(cli.RAW, cli.SYMBOLS)
    adm = B.admit(raw, cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    assert frame_sha == binding["canonical_bars"]["sha256"]
    data = minute_frame(frame, "NQ")
    ctl = C1RandomControl(cal["scheduled_sessions"], seed=spec["control"]["seed"], evaluation_sessions=binding["evaluation_sessions"])
    returned = []
    for i in range(data.n):
        out = ctl.on_minute(data.bar(i), lambda *a, **k: None)
        if out:
            returned.append(tuple(out[k] for k in KEYS))
    rows = journal(RUNS / "control_q_s1/journal.jsonl")
    journaled = []
    for r in rows:
        e = r["event"]
        p = e.get("payload") or {}
        if e.get("type") == "SIGNAL" and p.get("setup") == "random_control":
            journaled.append(tuple(p[k] for k in KEYS))
    combined = [r["event"] for r in rows if r["event"].get("type") == "SIGNAL"
                and isinstance((r["event"].get("payload") or {}).get("candidate"), list)]
    # attempt 1 prefix, event for event. Exactly two kinds of difference are expected from the disclosed repair and are
    # required to be the only ones: (1) RUN_STARTED names the admission binding it ran under and the strategy object
    # (the wrapper's class and source hash); (2) attempt 1's last row is the first FILTERED record at the colliding bar,
    # which the repaired run journals as one combined record (same id) holding it and the draw that crashed attempt 1.
    expected_header = {("feed", "admission_binding_sha256"), ("strategy", "class"), ("strategy", "source_sha256")}

    def norm(r):
        e = json.loads(json.dumps(r["event"]))
        if e.get("type") == "RUN_STARTED":
            for outer, inner in expected_header:
                e.get(outer, {}).pop(inner, None)
        return (r.get("event_id"), r.get("at_ms"), json.dumps(e, sort_keys=True))
    a1_rows = journal(ATTEMPT1 / "control_q_s1/journal.jsonl")
    a1 = [norm(r) for r in a1_rows]
    final = [norm(r) for r in rows]
    head_equal = a1[:-1] == final[:len(a1) - 1]
    last, combined_row = a1_rows[-1], rows[len(a1_rows) - 1]
    lp, cp = last["event"].get("payload") or {}, combined_row["event"].get("payload") or {}
    collision_ok = (last["event_id"] == combined_row["event_id"] and last["at_ms"] == combined_row["at_ms"]
                    and lp.get("result") == cp.get("result") == "FILTERED" and lp.get("bar_end") == cp.get("bar_end")
                    and isinstance(cp.get("candidate"), list) and lp.get("candidate") in cp["candidate"] and len(cp["candidate"]) == 2
                    and set(lp.get("blockers") or []) <= set(cp.get("blockers") or []))
    header_a1 = next(r["event"] for r in a1_rows if r["event"]["type"] == "RUN_STARTED")
    header_final = next(r["event"] for r in rows if r["event"]["type"] == "RUN_STARTED")
    header_diff = sorted((o, i) for o in ("feed", "strategy") for i in set(header_a1.get(o, {})) | set(header_final.get(o, {}))
                         if header_a1.get(o, {}).get(i) != header_final.get(o, {}).get(i))
    prefix_equal = head_equal and collision_ok and set(header_diff) <= expected_header
    return {"returned_by_unwrapped_control": len(returned), "journaled_random_signals": len(journaled),
            "identical": returned == journaled, "combined_filtered_records": len(combined),
            "combined_sessions": sorted({c["signal_id"].split(":")[0] for c in combined}),
            "attempt1_prefix_events": len(a1), "attempt1_prefix_identical": prefix_equal,
            "attempt1_expected_differences": {"run_started_fields": [".".join(x) for x in header_diff],
                                              "collision_row": {"seq": combined_row["seq"], "event_id": combined_row["event_id"],
                                                                "attempt1_payload": lp, "final_payload": cp, "ok": collision_ok},
                                              "all_other_rows_identical": head_equal},
            "pass": returned == journaled and prefix_equal}


def refusals() -> dict:
    rows = journal(RUNS / "acct_s1/journal.jsonl")
    rep = json.loads((RUNS / "acct_s1/report.json").read_text())
    arm = next(iter(rep["arms"]))
    trades = sorted(rep["arms"][arm]["trades"], key=lambda t: t["exit_at_ms"])
    signals = {r["event"]["signal_id"]: r["event"]["payload"] for r in rows if r["event"].get("type") == "SIGNAL"}
    by_session = defaultdict(float)
    for t in trades:
        by_session[t["session"]] += t["net_cents"] / 100
    sessions = sorted({r["event"]["session"] for r in rows if r["event"].get("type") == "SESSION"})
    eod, cum, high = {}, 0.0, 0.0
    floor_before = {}
    for s in sessions:                                       # trailing floor in force during session s
        floor_before[s] = min(0.0, high - 2000.0)
        cum += by_session.get(s, 0.0)
        eod[s] = cum
        high = max(high, cum)
    start_of = {}
    prev = 0.0
    for s in sessions:
        start_of[s] = prev
        prev = eod[s]
    checked, problems = 0, []
    for r in rows:
        e = r["event"]
        if e.get("type") != "DECISION" or "RISK_OR_LIQUIDITY_CAP" not in (e.get("reasons") or []):
            continue
        sig = signals[e["signal_id"]]
        day = sig["session"]
        pnl = sum(t["net_cents"] / 100 for t in trades if t["exit_at_ms"] < r["at_ms"])
        start, floor = start_of[day], floor_before[day]
        cap = min(250.0, 0.005 * (50000.0 + pnl), 500.0 + (pnl - start), pnl - floor - 100.0)
        worst = sig["direction"] * (sig["limit"] - sig["stop"])
        per = (worst + 3 * 0.25) * 2.0 + 1.22
        qty = min(10, int(max(0.0, cap) // per) if per > 0 else 0, int(sig["prior5_volume"] * 0.01))
        p = e.get("policy") or {}
        same = (abs(pnl - p.get("pnl", math.nan)) < 1e-6 and abs(floor - p.get("eod_floor", math.nan)) < 1e-6
                and abs(cap - p.get("risk_cap", math.nan)) < 1e-6 and qty == p.get("planned_quantity") and qty < 1)
        checked += 1
        if not same:
            problems.append({"signal": e["signal_id"], "mine": [pnl, floor, cap, qty], "journal": [p.get("pnl"), p.get("eod_floor"), p.get("risk_cap"), p.get("planned_quantity")]})
    return {"refusals_checked": checked, "mismatches": problems[:20], "pass": checked == 226 and not problems}


def risk_and_costs(spec, evaluation) -> dict:
    out, problems = {}, []
    for trial, t in spec["trials"].items():
        rep = json.loads((RUNS / t["run"] / "report.json").read_text())
        arm = f"{spec['id']}:{t['run']}:" + (f"R{Fraction(t['reward']).numerator}/{Fraction(t['reward']).denominator}" if Fraction(t["reward"]).denominator != 1 else f"R{Fraction(t['reward']).numerator}")
        slip = spec["runs"][t["run"]]["slip"]
        trades = [x for x in rep["arms"][arm]["trades"] if x["exit_kind"] != "OPEN" and x["session"] in evaluation]
        r = []
        for x in trades:
            if x["fees_cents"] != 122 * x["quantity"] or x["net_cents"] != x["gross_cents"] - x["fees_cents"]:
                problems.append({"trial": trial, "trade": x["client_id"], "problem": "fees or net"})
            denom = (abs(x["entry_fill"] - x["stop"]) + slip) * 50 * x["quantity"] + x["fees_cents"]
            r.append(x["net_cents"] / denom)
        out[trial] = {"trades": len(trades), "net_usd": sum(x["net_cents"] for x in trades) / 100, "fees_usd": sum(x["fees_cents"] for x in trades) / 100,
                      "mean_net_r": float(np.mean(r)) if r else None}
    return {"by_trial": out, "problems": problems[:20], "pass": not problems}


def hypotheses(spec, evaluation, risk) -> dict:
    e = json.loads((RUNS / "evaluation.json").read_text())
    def rows(trial):
        t = spec["trials"][trial]
        rep = json.loads((RUNS / t["run"] / "report.json").read_text())
        arm = next(a for a in rep["arms"] if a.endswith(":R2") or (t["reward"] != "2" and a.endswith(t["reward"])))
        slip = spec["runs"][t["run"]]["slip"]
        return [(x["session"], x["net_cents"], x["net_cents"] / ((abs(x["entry_fill"] - x["stop"]) + slip) * 50 * x["quantity"] + x["fees_cents"]))
                for x in rep["arms"][arm]["trades"] if x["exit_kind"] != "OPEN" and x["session"] in evaluation]
    ev = spec["evaluation"]
    prim, ctrl, stress = rows(ev["primary"]), rows(ev["control"]), rows(ev["stress"])
    # H1: sessions that traded are the clusters; pooled mean over B resamples of the clusters
    groups = defaultdict(list)
    for s, _, r in prim:
        groups[s].append(r)
    keys = [s for s in evaluation if s in groups]
    sums = np.array([sum(groups[s]) for s in keys])
    counts = np.array([len(groups[s]) for s in keys], dtype=float)
    picks = np.random.default_rng(20261110).integers(0, len(keys), (20000, len(keys)))
    h1_draws = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    h1 = {"mean_net_r": float(sum(r for _, _, r in prim) / len(prim)), "lower_95": float(np.quantile(h1_draws, 0.05))}
    pday, cday = defaultdict(int), defaultdict(int)
    for s, c, _ in prim:
        pday[s] += c
    for s, c, _ in ctrl:
        cday[s] += c
    diff = np.array([pday[s] - cday[s] for s in evaluation], dtype=float)
    h2_draws = diff[np.random.default_rng(20261111).integers(0, len(diff), (20000, len(diff)))].mean(axis=1)
    h2 = {"mean_diff_cents": float(diff.mean()), "lower_95": float(np.quantile(h2_draws, 0.05))}
    h3 = {"net_cents": int(sum(c for _, c, _ in stress))}
    same = (abs(h1["mean_net_r"] - e["H1_mean_net_r"]["mean_net_r"]) < 1e-12 and abs(h1["lower_95"] - e["H1_mean_net_r"]["lower_95"]) < 1e-12
            and abs(h2["mean_diff_cents"] - e["H2_vs_control"]["mean_diff_cents"]) < 1e-9 and abs(h2["lower_95"] - e["H2_vs_control"]["lower_95"]) < 1e-9
            and h3["net_cents"] == e["H3_stress"]["net_cents"] and len(prim) == e["primary_trades"])
    return {"recomputed": {"H1": h1, "H2": h2, "H3": h3, "primary_trades": len(prim)},
            "evaluation_json": {"H1": e["H1_mean_net_r"], "H2": e["H2_vs_control"], "H3": e["H3_stress"], "primary_trades": e["primary_trades"]},
            "pass": same}


def main() -> int:
    spec, spec_sha, binding, cal = cli.bound()
    evaluation = set(binding["evaluation_sessions"])
    ordered = binding["evaluation_sessions"]
    checks = {"control_draws": control_draws(spec, binding, cal), "account_floor_refusals": refusals(),
              "risk_and_costs": risk_and_costs(spec, evaluation)}
    checks["hypotheses"] = hypotheses(spec, ordered, checks["risk_and_costs"])
    checks["verdict"] = "PASS" if all(v["pass"] for v in checks.values() if isinstance(v, dict)) else "FAIL"
    (cli.OUT / "AUDIT_CHECKS.json").write_text(json.dumps(checks, indent=1, default=str) + "\n")
    print(json.dumps({k: (v["pass"] if isinstance(v, dict) else v) for k, v in checks.items()}, indent=1))
    print(json.dumps({"control": {k: checks["control_draws"][k] for k in ("returned_by_unwrapped_control", "journaled_random_signals", "identical", "combined_filtered_records", "attempt1_prefix_events", "attempt1_prefix_identical")},
                      "refusals_checked": checks["account_floor_refusals"]["refusals_checked"],
                      "hypotheses": checks["hypotheses"]["recomputed"]}, indent=1, default=str))
    return 0 if checks["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
