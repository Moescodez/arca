"""SWEEP-WIDE v1: score the owner's TradingView EVENTS exports (NQ1! and ES1!, pooled) once per window.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/sweep_wide_analyse.py --window discovery \
        --nq <NQ_EVENTS.csv> --es <ES_EVENTS.csv>

Refuses unless the spec matches its sha file, every pinned file matches, the four trials are registered under this
spec, the window has not been analysed, and (for confirmation) discovery promoted a trial. Writes
reports/research/sweep_wide_v1/<window>/RESULT.json. Registered result: the four trials, pooled, Holm. Report-only:
with / against / no 15m trend, longs and shorts (inside each trial), each market alone, each year. Dollar figures
re-size the same R at the risk scenarios.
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

from src.research import sweep_wide as E  # noqa: E402
from src.research.mnq_qqqflow_analysis import read_rows  # noqa: E402

SPEC = ROOT / "docs/research/sweep_wide/SPEC_v1.json"
OUT = ROOT / "reports/research/sweep_wide_v1"
WINDOWS = {"discovery": (20190102, 20201231), "confirmation": (20210104, 20221031)}
RISK_SCENARIOS = (400, 250, 500, 1000)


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


def pooled(nq_csv: Path, es_csv: Path, lo: int, hi: int) -> list:
    events = []
    for market, path in (("NQ", nq_csv), ("ES", es_csv)):
        ev = [e for e in E.events_from_export(read_rows(path), market) if lo <= e["date"] <= hi]
        if not ev:
            raise SystemExit(f"no {market} recorder events in this window: check the export (Mode EVENTS, {market}1!, 5m)")
        events += ev
    return events


def controls(events: list) -> dict:
    out = {"with_15m_trend": E.score([e for e in events if e["htf"] == e["d"]]),
           "against_15m_trend": E.score([e for e in events if e["htf"] == -e["d"]]),
           "no_15m_trend": E.score([e for e in events if e["htf"] == 0])}
    for m in ("NQ", "ES"):
        out[f"{m}_only"] = E.score([e for e in events if e["market"] == m])
    for y in sorted({e["date"] // 10000 for e in events}):
        out[f"year_{y}"] = E.score([e for e in events if e["date"] // 10000 == y])
    return out


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--window", choices=list(WINDOWS), required=True)
    a.add_argument("--nq", type=Path, required=True)
    a.add_argument("--es", type=Path, required=True)
    args = a.parse_args()
    spec = preflight(args.window)
    lo, hi = WINDOWS[args.window]
    events = pooled(args.nq, args.es, lo, hi)
    score = E.score(events)
    if args.window == "confirmation":
        chosen = json.loads((OUT / "discovery" / "RESULT.json").read_text())["score"]["best_trial"]
        score["confirmation_trial"] = chosen
        c = score["trials"][chosen]
        score["confirmation_pass"] = bool(c["n"] >= 100 and c["net_R"] >= 0.10 and c["stress_R"] >= 0.05
                                          and score["p_holm"][chosen] is not None and score["p_holm"][chosen] < 0.05)
    sizing = {x: {f"${r}": round(score["trials"][x]["total_R"] * r, 2) for r in RISK_SCENARIOS} for x in E.TRIALS}
    result = {"study": spec["id"], "window": args.window, "spec_sha256": sha(SPEC),
              "inputs": {"nq_events_csv_sha256": sha(args.nq), "es_events_csv_sha256": sha(args.es), "events_in_window": len(events)},
              "score": score, "report_only_controls": controls(events), "total_usd_at_risk_scenarios": sizing,
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_execution_enabled": False}
    (OUT / args.window).mkdir(parents=True, exist_ok=True)
    (OUT / args.window / "RESULT.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({k: result[k] for k in ("window", "inputs")}, indent=1))
    print(json.dumps({"best_trial": score["best_trial"], "promote": score["promote_to_confirmation"], "p_holm": score["p_holm"],
                      "net_R": {x: score["trials"][x]["net_R"] for x in E.TRIALS}}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
