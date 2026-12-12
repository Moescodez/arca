"""TREND-PORTFOLIO v1: score the owner's two TradingView exports (recorder groups A and B, Mode MONTHLY) once per window.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/trend_portfolio_analyse.py --window discovery --a <A.csv> --b <B.csv>

Refuses unless the spec matches its sha file, every pinned file matches, both trials are registered under this spec, the
window has not been analysed, and (for confirmation) discovery promoted a trial. Writes
reports/research/trend_portfolio_v1/<window>/RESULT.json, including the report-only micro-sizing feasibility.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import trend_portfolio as T  # noqa: E402
from src.research.mnq_qqqflow_analysis import read_rows  # noqa: E402

SPEC = ROOT / "docs/research/trend_portfolio/SPEC_v1.json"
OUT = ROOT / "reports/research/trend_portfolio_v1"
# holding months (P&L of the position set at the start of the month); the last needs the next month's execution price
WINDOWS = {"discovery": (199001, 200912), "confirmation": (201001, 202209)}
GROUP_A = {"ES1!", "NQ1!", "RTY1!", "YM1!", "ZT1!", "ZF1!", "ZN1!", "ZB1!", "6E1!", "6J1!", "6B1!"}
GROUP_B = {"6A1!", "6C1!", "6S1!", "GC1!", "SI1!", "HG1!", "CL1!", "NG1!", "ZC1!", "ZS1!", "ZW1!"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preflight(window: str) -> dict:
    spec = json.loads(SPEC.read_text())
    if sha(SPEC) != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    for rel, digest in spec["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"frozen code changed: {rel}")
    from src.research.experiment_registry import read_registry
    regs = {r.get("strategy_id"): r.get("spec_sha256") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    missing = [i for i in spec["registry_ids"] if regs.get(i) != sha(SPEC)]
    if missing:
        raise SystemExit(f"not registered under this spec: {missing}")
    if (OUT / window / "RESULT.json").exists():
        raise SystemExit(f"{window} already analysed: runs once")
    if window == "confirmation":
        disc = OUT / "discovery" / "RESULT.json"
        if not disc.exists() or not json.loads(disc.read_text())["score"]["promote_to_confirmation"]:
            raise SystemExit("confirmation is opened only after a recorded discovery result that promoted a trial")
    return spec


def load(a: Path, b: Path) -> dict:
    da, db = T.parse_markers(read_rows(a)), T.parse_markers(read_rows(b))
    if not da or set(da) - GROUP_A or not db or set(db) - GROUP_B:
        raise SystemExit(f"unexpected markets: A={sorted(da)}, B={sorted(db)} (check Group input and Mode MONTHLY)")
    return {**da, **db}


def coverage(data: dict, lo: int, hi: int) -> dict:
    """Outcome-blind: months with a usable record per market inside the window."""
    months = set(T._months(lo, hi))
    return {s: sum(1 for ym in d if ym in months and d[ym]["ex"] is not None) for s, d in sorted(data.items())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", choices=list(WINDOWS), required=True)
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, required=True)
    args = ap.parse_args()
    spec = preflight(args.window)
    lo, hi = WINDOWS[args.window]
    data = load(args.a, args.b)
    score = T.evaluate(data, lo, hi)
    if args.window == "confirmation":
        chosen = json.loads((OUT / "discovery" / "RESULT.json").read_text())["score"]["best_trial"]
        c = score["trials"][chosen]
        score["confirmation_trial"] = chosen
        score["confirmation_pass"] = bool((c["net"]["sharpe"] or 0) >= 0.30 and c["p_twins"] < 0.05)
    months = T._months(lo, hi)
    best = score["best_trial"]
    feas = T.feasibility(data, T.signals(data, months)[best], months)
    result = {"study": spec["id"], "window": args.window, "months": [lo, hi], "spec_sha256": sha(SPEC),
              "inputs": {"a_csv_sha256": sha(args.a), "b_csv_sha256": sha(args.b), "coverage_months": coverage(data, lo, hi)},
              "score": score, "feasibility_integer_micros": feas,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_execution_enabled": False}
    (OUT / args.window).mkdir(parents=True, exist_ok=True)
    (OUT / args.window / "RESULT.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({"window": args.window, "best_trial": best, "promote": score["promote_to_confirmation"],
                      **{t: {"net_sharpe": score["trials"][t]["net"]["sharpe"], "p_holm": score["trials"][t]["p_holm"]} for t in T.TRIALS}},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
