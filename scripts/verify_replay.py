#!/usr/bin/env python3
"""Check the replay engine against every saved registered MNQ v2 run, and write the result.

Reproduces the 12 presets at both cost levels field by field, repeats each run with
different step batching, audits the recorded event order, replays data cut at sample
minutes, and checks that EMA rounding reverses no rule comparison. Adds no registry
row and no new trial. No provider, TradingView or broker access. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/verify_replay.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import replay_engine as R  # noqa: E402
from src.backtest import replay_service as service  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research.advanced_price_action.stage1_analysis import resample_rth  # noqa: E402

OUTPUT = ROOT / "reports/futures/replay/verification_v1"
CUT_OFFSETS = (15, 75, 76, 200, 376, 389)


def ema_rounding_flips(minute):
    """Does the replay's EMA ever reverse a comparison the rules make, against pandas' EMA? Checks every bar."""
    tick = .25
    report = {}
    for tf in (5, 15, 60):
        bars = resample_rth(minute, tf)
        theirs = {span: bars.close.ewm(span=span, adjust=False).mean() for span in (20, 50)}
        ours = {}
        for span in (20, 50):
            ema = R.EMA(span)
            ours[span] = pd.Series([ema.add(x) for x in bars.close], index=bars.index)

        def comparisons(e):
            shift = e[50].shift(3)
            return [bars.close > e[20], bars.close < e[20], bars.low <= e[20], bars.high >= e[20], bars.close >= e[20] + tick, bars.close <= e[20] - tick,
                    e[20] > e[50], e[20] < e[50], e[50] > shift, e[50] < shift]

        pairs = list(zip(comparisons(ours), comparisons(theirs)))
        report[str(tf)] = {"bars": len(bars), "comparisons": len(bars) * len(pairs), "flips": int(sum((a != b).sum() for a, b in pairs)),
                           "largest_ema_difference": float(max((ours[s] - theirs[s]).abs().max() for s in (20, 50)))}
    return report


def main():
    started = time.time()
    plan, changed = service.study()
    if changed:
        raise SystemExit("⚠️ Registered source changed since registration: " + ", ".join(changed))
    data, info = service.dataset()
    frame = pd.read_pickle(ROOT / info["snapshot"])
    registry_before = len(registry.read_registry())
    sample_days = [info["evaluation_sessions"][i] for i in (0, 60, 120, 178)]
    rows, problems = [], []
    for preset in plan["presets"]:
        config = preset["config"]
        for slip in (1, 3):
            report = service.verify_preset(config["id"], slip)
            engine = R.ReplayEngine(data, config, info, slip=slip, retain_events=True).run()
            audit = R.audit_events(engine.events, config["tf"])
            cuts = [int(frame.index[frame.session_end_date.eq(day)][0]) + offset for day in sample_days for offset in CUT_OFFSETS] if slip == 1 else []
            prefix = R.prefix_audit(frame, config, info, cuts, slip=slip) if cuts else []
            row = {**report, "event_audit_problems": audit[:10], "events_recorded": len(engine.events), "prefix_cuts_checked": len(cuts), "prefix_problems": prefix,
                   "exit_reasons": sorted({t["exit_reason"] for t in engine.trades}),
                   "uncertainty_codes": sorted({u["code"] for t in engine.trades for u in t["uncertainty"]})}
            rows.append(row)
            passed = row["identical_to_saved_run"] and row["repeat_chain_identical"] and not audit and not prefix
            if not passed:
                problems.append(config["id"] + f" slip {slip}")
            print(f"{'✅' if passed else '❌'} {config['id']} {slip}t: {report['trades']} trades, {report['decisions']} decisions, net {report['net_usd']:.2f}, "
                  f"{row['uncertainty_flags']} flags, {len(cuts)} cuts, chain {report['evidence_chain'][:12]}")
    rounding = ema_rounding_flips(frame)
    if any(row["flips"] for row in rounding.values()):
        problems.append("EMA rounding reverses a rule comparison")
    if len(registry.read_registry()) != registry_before:
        problems.append("Registry changed during verification")
    code = w.sha(R.__file__)
    result = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "runs": rows, "runs_compared": len(rows),
              "ema_rounding_check": rounding, "dataset_sha256": info["sha256"], "engine_sha256": code, "verifier_sha256": w.sha(__file__), "execution_model": R.EXECUTION_MODEL,
              "execution_model_doc_sha256": w.sha(service.MODEL_DOC), "registry_rows_added": 0, "seconds": round(time.time() - started, 1),
              "classification": service.CLASSIFICATION, "broker_execution_enabled": False, "tradingview_used": False,
              "not_established": ["Independent validation", "TradingView parity", "Tick-level fills, queue position or fill probability"]}
    target = OUTPUT / f"verification_{code[:12]}_{w.sha(__file__)[:8]}.json"
    if target.exists():
        raise SystemExit(f"⚠️ {target.name} already exists. Earlier verification output is kept, not overwritten.")
    w.write(target, result)
    (target.with_suffix(".sha256")).write_text(w.sha(target) + "\n")
    print(f"{'✅' if not problems else '❌'} {result['verification']}: {len(rows)} runs in {result['seconds']} s. {target.relative_to(ROOT)}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
