"""SWEEP-WIDE-LONG v1: score the owner's TradingView EVENTS exports (NQ1! and ES1!, frozen SWEEP-WIDE recorder, inputs
20210104..20221031) once. One registered trial: longs only, S05_2R. Everything else is report-only.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/sweep_wide_long_analyse.py --nq <NQ.csv> --es <ES.csv>

Refuses unless the spec matches its sha file, every pinned file matches, the trial is registered under this spec and
the window has not been analysed. Counts long trades first (no outcome read) and stops if there are fewer than 100.
Writes reports/research/sweep_wide_long_v1/RESULT.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import sweep_wide as E  # noqa: E402
from src.research.mnq_qqqflow_analysis import read_rows  # noqa: E402

SPEC = ROOT / "docs/research/sweep_wide/LONG_SPEC_v1.json"
OUT = ROOT / "reports/research/sweep_wide_long_v1"
WINDOW = (20210104, 20221031)
TRIAL = "S05_2R"
MIN_N = 100
RISK_SCENARIOS = (400, 250, 500, 1000)


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preflight() -> dict:
    spec = json.loads(SPEC.read_text())
    if sha(SPEC) != (SPEC.parent / "LONG_SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from LONG_SPEC_v1.sha256")
    for rel, digest in spec["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"frozen code changed: {rel}")
    from src.research.experiment_registry import read_registry
    regs = {r.get("strategy_id"): r.get("spec_sha256") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    if regs.get(spec["registry_ids"][0]) != sha(SPEC):
        raise SystemExit(f"not registered under this spec: {spec['registry_ids'][0]}")
    if (OUT / "RESULT.json").exists():
        raise SystemExit("already analysed: runs once")
    return spec


def load(nq: Path, es: Path) -> list:
    lo, hi = WINDOW
    events = []
    for market, path in (("NQ", nq), ("ES", es)):
        ev = [e for e in E.events_from_export(read_rows(path), market) if lo <= e["date"] <= hi]
        if not ev:
            raise SystemExit(f"no {market} recorder events in 2021-01-04..2022-10-31: check the export inputs (Emit from 20210104, to 20221031)")
        events += ev
    return events


def long_count(events: list) -> int:
    """Outcome-blind: counts filled long trades without reading any R."""
    return sum(1 for e in events if e["status"] == "OK" and e["d"] == 1)


def decide(events: list) -> dict:
    longs = [e for e in events if e["d"] == 1]
    s = E.score(longs)
    t = s["trials"][TRIAL]
    r = [e[f"{TRIAL}_r"] for e in longs if e["status"] == "OK"]
    half = 1.96 * statistics.stdev(r) / math.sqrt(len(r)) if len(r) > 1 else None
    p = s["p_raw"][TRIAL]
    passed = bool(t["n"] >= MIN_N and t["net_R"] >= 0.10 and t["stress_R"] >= 0.05 and t["gross_R"] >= 0.15 and p is not None and p < 0.05)
    return {"trial": TRIAL, "side": "long", "n": t["n"], "net_R": t["net_R"], "net_R_95ci": [t["net_R"] - half, t["net_R"] + half] if half else None,
            "stress_R": t["stress_R"], "gross_R": t["gross_R"], "win_rate": t["win_rate"], "diff_vs_twins_R": t["diff_vs_twins_R"],
            "p_one_sided_vs_twins": p, "max_drawdown_R": t["max_drawdown_R"], "worst_losing_streak": t["worst_losing_streak"],
            "cost_share_median": t["cost_share_median"], "pass": passed,
            "usd_at_risk_scenarios": {f"${k}": round(t["total_R"] * k, 2) for k in RISK_SCENARIOS}}


def report_only(events: list) -> dict:
    longs = [e for e in events if e["d"] == 1]
    out = {"longs_all_trials": E.score(longs), "shorts_all_trials": E.score([e for e in events if e["d"] == -1])}
    for m in ("NQ", "ES"):
        out[f"longs_{m}"] = E.score([e for e in longs if e["market"] == m])
    for y in (2021, 2022):
        out[f"longs_{y}"] = E.score([e for e in longs if e["date"] // 10000 == y])
    for name, f in (("with_15m_trend", lambda e: e["htf"] == 1), ("against_15m_trend", lambda e: e["htf"] == -1), ("no_15m_trend", lambda e: e["htf"] == 0)):
        out[f"longs_{name}"] = E.score([e for e in longs if f(e)])
    return out


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--nq", type=Path, required=True)
    a.add_argument("--es", type=Path, required=True)
    args = a.parse_args()
    spec = preflight()
    events = load(args.nq, args.es)
    n_long = long_count(events)
    base = {"study": spec["id"], "spec_sha256": sha(SPEC), "window": "2021-01-04..2022-10-31",
            "inputs": {"nq_events_csv_sha256": sha(args.nq), "es_events_csv_sha256": sha(args.es), "events_in_window": len(events), "long_trades": n_long},
            "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_execution_enabled": False}
    OUT.mkdir(parents=True, exist_ok=True)
    if n_long < MIN_N:
        result = {**base, "status": "STOPPED_COUNT_CHECK", "decision": f"{n_long} long trades < {MIN_N}; no outcome read"}
        (OUT / "RESULT.json").write_text(json.dumps(result, indent=1) + "\n")
        print(json.dumps(result, indent=1))
        return 0
    result = {**base, "status": "SCORED", "decision": decide(events), "report_only": report_only(events)}
    (OUT / "RESULT.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({k: result[k] for k in ("inputs", "decision")}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
