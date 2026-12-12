"""MNQ-QQQFLOW-SUPPORT-v1: analyse the owner's TradingView exports for one window (runs once per window).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_qqqflow_analyse.py --window discovery \
        --events path/to/EVENTS.csv --e1 path/to/E1.csv

Preflight: frozen spec and its hash, the registrations, the frozen code pins, and (validation only) a recorded discovery
result that promoted H3. Output: reports/research/mnq_qqqflow_support_v1/<window>/RESULT.json, written once.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import mnq_qqqflow_analysis as A  # noqa: E402

SPEC = ROOT / "docs/research/qqq_support_flow/SPEC_v1.json"
OUT = ROOT / "reports/research/mnq_qqqflow_support_v1"
RULES = ROOT / "configs/tradeify/select_rules_2026-11-30.json"
STUDY = "MNQ-QQQFLOW-SUPPORT-v1"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preflight(window: str) -> dict:
    spec = json.loads(SPEC.read_text())
    if sha(SPEC) != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    for rel, digest in spec["engine"]["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"frozen code changed: {rel}")
    from src.research.experiment_registry import read_registry
    regs = {r.get("strategy_id") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    missing = [i for i in spec["registry_ids"] if i not in regs]
    if missing:
        raise SystemExit(f"not registered: {missing}")
    if (OUT / window / "RESULT.json").exists():
        raise SystemExit(f"{window} already analysed: runs once")
    if window == "validation":
        disc = OUT / "discovery" / "RESULT.json"
        if not disc.exists() or not json.loads(disc.read_text())["events"]["H3_meets_marks"]:
            raise SystemExit("validation is opened only after a recorded discovery result that promoted H3")
    return spec


def broker_mean_R(rows) -> float:
    rs = []
    for t in A.pair_trades(rows):
        es = A._col(t["entry"], "signal")
        if not es.startswith("E1|"):
            continue
        kv = A._kv(es)
        fill = float(A._col(t["entry"], "price usd", "price"))
        risk = float(kv["st"]) - fill
        if risk > 0:
            rs.append((fill - float(A._col(t["exit"], "price usd", "price")) - A.COST_PTS) / risk)
    return statistics.mean(rs) if rs else 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", choices=["discovery", "validation"], required=True)
    ap.add_argument("--events", type=Path, required=True)
    ap.add_argument("--e1", type=Path, required=True)
    ap.add_argument("--draws", type=int, default=1000)
    a = ap.parse_args(argv)
    preflight(a.window)

    ev_rows, e1_rows = A.read_rows(a.events), A.read_rows(a.e1)
    evs = A.events_from_export(ev_rows)
    events = A.analyse_events(evs)

    from src.paper_execution.account_sim import load_rules
    rules = load_rules(RULES)
    sessions = sorted({e["d"][:4] + "-" + e["d"][4:6] + "-" + e["d"][6:] for e in evs})
    units = A.units_from_e1(e1_rows)
    twin_mean = statistics.mean([e["tw"] for e in A.h3_rows(evs)]) if A.h3_rows(evs) else 0.0
    delta = broker_mean_R(e1_rows) - twin_mean
    baseline_units = A.units_from_e1(e1_rows, shift_R=delta)
    grid = A.funded_grid(sessions, units, rules, draws=a.draws)
    base = A.funded_grid(sessions, baseline_units, rules, draws=a.draws)
    key = lambda r: (r["account"], r["policy"], r["risk"])
    base_by = {key(r): r for r in base}
    for r in grid:
        r["g8"] = A.g8(r, base_by[key(r)])

    result = {"study": STUDY, "window": a.window, "spec_sha256": sha(SPEC),
              "inputs": {"events_csv_sha256": sha(a.events), "e1_csv_sha256": sha(a.e1), "rules": str(RULES.relative_to(ROOT))},
              "events": events, "broker": {"trades": len(units), "zero_edge_shift_R": delta},
              "funded": grid,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "broker_execution_enabled": False}
    if a.window == "discovery":
        result["account_choice"] = {k: A.choose_account(grid)[k] for k in ("account", "policy", "risk")}
    else:
        disc = json.loads((OUT / "discovery" / "RESULT.json").read_text())["account_choice"]
        chosen = next(r for r in grid if (r["account"], r["policy"], r["risk"]) == (disc["account"], disc["policy"], disc["risk"]))
        result["funded_claim_G8"] = {**disc, **chosen["g8"]}
    (OUT / a.window).mkdir(parents=True, exist_ok=True)
    (OUT / a.window / "RESULT.json").write_text(json.dumps(result, indent=1, default=float))
    print(json.dumps({"window": a.window, "p_holm": events["p_holm"], "H3": events["hypotheses"]["H3"],
                      "H3_meets_marks": events["H3_meets_marks"]}, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
