#!/usr/bin/env python3
"""Two-window table for `c1_earlier_window_v1`, from saved files only. Runs nothing and writes no registry row.

    .venv/bin/python scripts/report_c1_earlier_window.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/c1_earlier_window_v1"


def money(v):
    return "n/a" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}"


def main():
    results, verification = w.read(OUT / "results.json"), w.read(OUT / "verification.json")
    batch = results["batch"]
    lines = ["# C1 unchanged, earlier window: `c1_earlier_window_v1`", "",
             f"Frozen trade-first engine, C1 rules unchanged, 2024-11-04 to 2025-03-14 (20 warm-up and 67 evaluation sessions). Verification {verification['verification']}: {verification['recomputed']} recomputed identically, {verification['trades_checked_by_arithmetic']} trades checked by arithmetic. "
             f"Development dates, after {results['registered_trials_including_this_batch']} registered trials. **Nothing here is evidence of an edge.**", "",
             f"Batch verdict under the fixed rule: **{batch['verdict']}**. Pooled net {money(batch['pooled_net_usd'])}, {batch['markets_positive']} of {batch['markets']} markets positive, pooled on the same fills +2 bps {money(batch['pooled_same_fills_plus_2_bps_usd'])}.", "",
             "| Market | Category | Trades | Net | Expectancy | PF | Max DD | Without best | Same fills +2 bps | 3 cents (fills) | Long | Short | Active sessions | Later window net (trades) | Ledger |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for c in results["cards"]:
        s, base = c["statistics"], w.read(OUT / "runs" / c["id"] / "base.json")
        days = [x["session"] for x in base["sessions"]]
        active = days.index(base["trades"][-1]["session"]) + 1 if base["trades"] else 0
        later = c["later_window"]
        lines.append(f"| {c['market']} | {c['disposition']} | {s['trades']} | {money(s['net_usd'])} | {money(s['expectancy_usd'])}, {s['expectancy_r']:.2f}R | {(s['profit_factor'] or 0):.2f} | {money(s['max_drawdown_closed_usd'])} | {money(s['net_without_best_trade_usd'])} | {money(c['same_fill_cost']['2']['net_usd'])} | "
                     f"{money(c['fill_eligibility']['net_3_cents_usd'])} ({c['fill_eligibility']['fills_3_cents']}) | {money(s['long']['net_usd'])} | {money(s['short']['net_usd'])} | {active} of {len(days)} | {money(later['net_usd'])} ({later['trades']}) | [trades](../../../../{c['ledger']}) |")
    lines += ["", "Reproduce: `scripts/run_c1_earlier_window.py --verify`. Evidence: `registration.json`, `admission.json`, `results.json`, `verification.json`.", ""]
    (OUT / "LEADERBOARD.md").write_text("\n".join(lines))
    sealed = {str(p.relative_to(OUT)): w.sha(p) for p in sorted(OUT.rglob("*")) if p.is_file() and p.name != "CHECKSUMS.json"}
    (OUT / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ {len(results['cards'])} rows, sealed {len(sealed)} files. {batch}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
