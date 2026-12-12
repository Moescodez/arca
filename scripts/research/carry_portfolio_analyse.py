"""CARRY-PORTFOLIO v1: score C1 and C2 once per window, from the frozen spec.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/carry_portfolio_analyse.py --window discovery

Refuses unless the spec matches its sha file, every pinned code file, raw page and TREND export matches, both trials
are registered under this spec, the window has not been analysed, and (for confirmation) discovery promoted a trial.
Writes reports/research/carry_portfolio_v1/<window>/RESULT.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import carry_portfolio as C  # noqa: E402
from src.research import trend_portfolio as T  # noqa: E402
from src.research.mnq_qqqflow_analysis import read_rows  # noqa: E402

DOC = ROOT / "docs/research/carry_portfolio"
SPEC = DOC / "SPEC_v1.json"
RAW = ROOT / "reports/research/carry_portfolio_v1/data_check/raw"
EXPORTS = ROOT / "reports/research/trend_portfolio_v1/exports"
OUT = ROOT / "reports/research/carry_portfolio_v1"
WINDOWS = {"discovery": C.DISCOVERY, "confirmation": C.CONFIRMATION}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def preflight(window: str) -> dict:
    if not SPEC.exists():
        raise SystemExit("no frozen spec")
    if sha(SPEC) != (DOC / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    spec = json.loads(SPEC.read_text())
    for rel, digest in spec["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"frozen code changed: {rel}")
    for name, digest in spec["inputs"]["raw_pages_sha256"].items():
        if sha(RAW / name) != digest:
            raise SystemExit(f"raw page changed: {name}")
    for rel, digest in spec["inputs"]["trend_exports_sha256"].items():
        if sha(EXPORTS / rel) != digest:
            raise SystemExit(f"TREND export changed: {rel}")
    from src.research.experiment_registry import read_registry
    regs = {r.get("strategy_id"): r.get("spec_sha256") for r in read_registry()
            if r.get("event_type") == "experiment_registration"}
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


def load_engine_data(window: str) -> dict:
    d = {}
    for g in "AB":
        d.update(T.parse_markers(read_rows(EXPORTS / window / f"{g}_{window}.csv")))
    if set(d) != set(T.CONTRACTS):
        raise SystemExit(f"unexpected markets in the {window} exports: {sorted(set(d) ^ set(T.CONTRACTS))}")
    return d


def measurement_report(cmap: dict, months: list) -> dict:
    """Report-only (D3, D2): measurements per market, in roll months, and ZC in 2000-2002."""
    mset = set(months)
    per, in_roll = Counter(), Counter()
    for r, v in cmap.items():
        for ym, x in v.items():
            if ym in mset:
                per[r] += 1
                in_roll[r] += (ym % 100) in C.calendar(r, ym)[1]
    zc_transition = sum(1 for ym in cmap.get("ZC", {}) if 200001 <= ym <= 200212 and ym in mset)
    return {"measurements": dict(per), "in_roll_months": dict(in_roll), "zc_2000_2002": zc_transition}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", choices=list(WINDOWS), required=True)
    args = ap.parse_args()
    spec = preflight(args.window)
    lo, hi = WINDOWS[args.window]
    data = load_engine_data(args.window)
    pairs = C.load_raw_dir(RAW)
    meas_months = T._months(T._shift(lo, 1), T._shift(hi, 1))
    cmap = C.carry_map(pairs, meas_months, window=C.WINDOW)
    months = T._months(lo, hi)
    trend = T.run(data, T.signals(data, months)["T1"], months)["months"]
    trend_t1 = {x["ym"]: x["ret"] for x in trend if x["n"] > 0}
    score = C.evaluate(data, cmap, lo, hi, trend_t1=trend_t1)
    if args.window == "confirmation":
        chosen = json.loads((OUT / "discovery" / "RESULT.json").read_text())["score"]["best_trial"]
        c = score["trials"][chosen]
        score["confirmation_trial"] = chosen
        score["confirmation_pass"] = bool((c["net"]["sharpe"] or 0) >= 0.30 and c["p_twins"] < 0.05)
    sig = C.signals(data, cmap, months)
    by_group = {}
    for t in C.TRIALS:
        by_group[t] = {}
        for g in sorted({v[0] for v in T.CONTRACTS.values()}):
            gs = {ym: {s: x for s, x in d.items() if T.CONTRACTS[s][0] == g} for ym, d in sig[t].items()}
            by_group[t][g] = T.stats(T.run(data, gs, months)["months"])
    sensitivity = {}
    for w in (3, 10):
        cm = C.carry_map(pairs, meas_months, window=w)
        sg = C.signals(data, cm, months)
        sensitivity[f"window_{w}"] = {t: T.stats(T.run(data, sg[t], months)["months"])["sharpe"] for t in C.TRIALS}
    result = {"study": spec["id"], "window": args.window, "months": [lo, hi], "spec_sha256": sha(SPEC),
              "score": score, "report_only": {"by_group": by_group, "measurement_window_sensitivity": sensitivity,
                                              "measurements": measurement_report(cmap, meas_months)},
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_execution_enabled": False}
    (OUT / args.window).mkdir(parents=True, exist_ok=True)
    (OUT / args.window / "RESULT.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({"window": args.window, "best_trial": score["best_trial"],
                      "promote": score["promote_to_confirmation"],
                      **{t: {"net_sharpe": score["trials"][t]["net"]["sharpe"], "p_holm": score["trials"][t]["p_holm"]}
                         for t in C.TRIALS}}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
