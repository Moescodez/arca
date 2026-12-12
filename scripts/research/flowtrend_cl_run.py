#!/usr/bin/env python3
"""FLOWTREND-CL-v1 (Sleeve B): the one discovery run. One counted trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_run.py                      # main session only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_run.py --synthetic --out DIR  # tests only

The real path refuses unless the frozen spec and every pinned file match, FLOWTREND-CL-v1 is registered with that
spec's hash, every raw chunk matches its acquisition receipt, the recorded stage-0 result permits the run (RUN, or
OWNER_DECIDES with the owner's recorded go), stage 0's counts reproduce, and no run has started before.

Report order: fill count and unfilled signals first; net R, d, both t values and the baseline; by year and side; Sharpe
at 4.12 and 6.12 ticks with the cost-fragile label; then, report-only and never in the verdict: neighbours, and from the
saved ledger net R and d by fill kind and the deflated Sharpe at 1 and at 5 configurations (house function
src/research/deflated_sharpe.py). The verdict reads t_adjusted. SUPPORTED_IN_DISCOVERY is not validation.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import deflated_sharpe  # noqa: E402
from src.research import flowtrend_cl as ft  # noqa: E402

OUT = ROOT / "reports/research/flowtrend_cl/run_v1"
SOURCE = "scripts/research/flowtrend_cl_run.py"


def evaluate(prep: ft.Prepared, table: ft.Table, eia_rows: list[dict]) -> tuple[dict, list[dict]]:
    cache: dict = {}
    result = ft.run_discovery(prep, table, cache)
    ledger = result.pop("ledger")
    result["neighbours_report_only"] = ft.run_neighbours(prep, eia_rows, cache, table.params)
    return result, ledger


def ledger_report(path: Path) -> dict:
    """Report-only figures computed from the saved ledger: net R and d by fill kind (filled at the open against one
    tick through), and the deflated Sharpe of filled trades' net R at 1 and at 5 configurations."""
    with path.open(newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("filled") == "True"]
    num = lambda r, k: float(r[k]) if r.get(k) not in (None, "") else None
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    by_kind = {}
    for kind in sorted({r["fill_kind"] for r in rows}):
        got = [r for r in rows if r["fill_kind"] == kind]
        by_kind[kind] = {"filled": len(got), "mean_net_r": mean([num(r, "net_r") for r in got]),
                         "mean_d": mean([num(r, "d") for r in got if num(r, "d") is not None])}
    net, dsr = [num(r, "net_r") for r in rows], {}
    for basis, n in (("1 configuration: the frozen setting", 1), ("5 configurations: the frozen setting and its 4 neighbours", 5)):
        try:
            dsr[str(n)] = deflated_sharpe.dsr(net, n, trial_basis=basis)
        except ValueError as exc:
            dsr[str(n)] = {"n_trials": n, "trial_basis": basis, "deflated_sharpe_ratio": None, "reason": str(exc)}
    return {"source": path.name, "label": "report only: not part of the verdict", "by_fill_kind": by_kind,
            "deflated_sharpe": dsr}


def write(out: Path, result: dict, ledger: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "ledger.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(ledger[0]) if ledger else ["trade_date", "filled"])
        writer.writeheader()
        writer.writerows(ledger)
    result["ledger_sha256"] = ft.sha(out / "ledger.csv")
    result["from_saved_ledger_report_only"] = ledger_report(out / "ledger.csv")
    (out / "RESULT.json").write_text(json.dumps(ft.jsonable(result), indent=1) + "\n")


def report(result: dict) -> str:
    c, p, s, f = result["counts"], result["primary"], result["stress"], result["cost_fragility"]
    fmt = lambda x: "n/a" if x is None else f"{x:+.3f}"
    lines = [f"Fills: {c['filled']} of {c['tested_signals']} tested signals; unfilled {c['unfilled']}"
             f" (clean signals {c['clean_signals']}, dropped for fewer than 10 twins {c['dropped_fewer_than_10_twins']})",
             f"Pairs in the statistic: {c['pairs_in_statistic']} (filled with no filled twin: {c['filled_without_a_filled_twin']},"
             f" their mean net R {fmt(c['unpaired_mean_net_r'])})",
             f"Mean net R {fmt(p['mean_net_r'])} at {p['cost_ticks']} ticks; d {fmt(p['mean_d'])}; t adjusted {fmt(p['t_adjusted'])} "
             f"(verdict), unadjusted {fmt(p['t_unadjusted'])}; baseline {fmt(p['baseline_mean_net_r'])}",
             f"Stress {s['cost_ticks']} ticks: mean net R {fmt(s['mean_net_r'])}; d {fmt(s['mean_d'])}; t adjusted {fmt(s['t_adjusted'])}",
             f"Sharpe {fmt(f['sharpe_at_4_12'])} at 4.12, {fmt(f['sharpe_at_6_12'])} at 6.12: {f['label']}"]
    lines += [f"  {k}: {v['filled']} filled of {v['signals']}, net R {fmt(v['mean_net_r'])}, d {fmt(v['mean_d'])}"
              for part in ("by_year", "by_side") for k, v in result[part].items()]
    lines += [f"  neighbour (report only) {k}: {v['filled']} filled, net R {fmt(v['mean_net_r'])}, d {fmt(v['mean_d'])}, "
              f"t adjusted {fmt(v['t_adjusted'])}" for k, v in result["neighbours_report_only"].items()]
    saved = result["from_saved_ledger_report_only"]
    lines += [f"  fill kind (report only) {k}: {v['filled']} filled, net R {fmt(v['mean_net_r'])}, d {fmt(v['mean_d'])}"
              for k, v in saved["by_fill_kind"].items()]
    lines += [f"  deflated Sharpe (report only) at {k} configuration(s): {fmt(v['deflated_sharpe_ratio'])}"
              for k, v in saved["deflated_sharpe"].items()]
    lines.append(f"Verdict: {result['verdict']}. {result['verdict_note']}")
    return "\n".join(lines)


def synthetic(out: Path, seed: int, sessions: int) -> dict:
    out = out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise SystemExit("refused: --synthetic writes outside the repository only")
    prep = ft.prepare(ft.synthetic_minutes(seed=seed, sessions=sessions))
    rows = ft.eia_fallback_calendar(date.fromisoformat(str(prep.dates[0])), date.fromisoformat(str(prep.dates[-1])))
    result, ledger = evaluate(prep, ft.build_table(prep, rows), rows)
    result.update(synthetic=True, seed=seed)
    write(out, result, ledger)
    return result


def real() -> dict:
    from src.research.experiment_registry import read_registry, record_spec_experiment_outcome
    spec, digest = ft.verify_pins(ROOT)
    rows = read_registry()
    ft.require_registration(rows, digest)
    stage = ft.run_permitted(rows)["payload"]
    if OUT.exists() or any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == ft.ID for r in rows):
        raise SystemExit("refused: the discovery run has already started or finished; it is run once")
    if stage["spec_sha256"] != digest or ft.sha(ROOT / stage["result_file"]) != stage["result_sha256"]:
        raise SystemExit("refused: the recorded stage-0 result does not match this spec or its saved file")
    raw = ft.verify_raw(ROOT, rows)
    prep = ft.prepare(ft.load_raw(ROOT / ft.RAW_REL))
    calendar = json.loads((ROOT / ft.CALENDAR_REL).read_text())
    table = ft.build_table(prep, calendar["rows"])
    counts = ft.stage0(table)["gate"]
    if (counts.get("n"), counts.get("N_tw")) != (stage["n"], stage["N_tw"]):
        raise SystemExit("refused: stage 0's counts do not reproduce on these bars")
    OUT.mkdir(parents=True)
    (OUT / "RUN_STARTED.json").write_text(json.dumps({"started_at": datetime.now(timezone.utc).isoformat(), "spec_sha256": digest}) + "\n")
    result, ledger = evaluate(prep, table, calendar["rows"])
    result.update(spec_sha256=digest, calendar_sha256=spec["calendar"]["sha256"], raw_sha256=raw, stage0=stage,
                  partition=f"discovery {ft.DATA_START}..{ft.DATA_END_EXCLUSIVE} (exclusive)",
                  labels=spec["data"]["labels"])
    write(OUT, result, ledger)
    outcome = {k: result[k] for k in ("verdict", "counts", "primary", "stress", "conditions", "cost_fragility", "ledger_sha256",
                                      "from_saved_ledger_report_only")}
    outcome.update(result_file=str((OUT / "RESULT.json").relative_to(ROOT)), result_sha256=ft.sha(OUT / "RESULT.json"),
                   sleeve=ft.SLEEVE, note="Discovery only; support is not validation. Neighbours are report-only.")
    record_spec_experiment_outcome(strategy_id=ft.ID, spec_sha256=digest, outcome=ft.jsonable(outcome), status=result["verdict"],
                                   source=SOURCE, recorded_at=datetime.now(timezone.utc).isoformat())
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--sessions", type=int, default=320)
    args = ap.parse_args(argv)
    if args.synthetic:
        if not args.out:
            raise SystemExit("--synthetic needs --out DIR")
        result = synthetic(Path(args.out), args.seed, args.sessions)
    else:
        result = real()
    print(report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
