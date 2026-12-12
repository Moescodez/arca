#!/usr/bin/env python3
"""What separates C1's winning trades from its losing ones, across six markets and two windows.

Reads saved, verified ledgers only: no price data, no run, no registry row. Every split is
fixed below before the ledgers are read, and each is judged by whether it points the same
way in both windows. A split that helps in one window only is reported as such. Nothing here
is a tested modification: any rule it suggests needs a new versioned spec and unseen dates.

    .venv/bin/python scripts/analyze_c1_trades.py
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
OUT = BASE / "c1_trade_analysis_v1"
MARKETS = ("SPY", "QQQ", "IWM", "SMH", "NVDA", "JPM")
WINDOWS = {"earlier": ("c1_earlier_window_v1", "TF-C1-EARLIER-{m}-v1"), "later": ("cross_market_families_v1", None)}
LATER_ID = {"SPY": "TF-C1-CROSS-SPY-v1", "QQQ": "TF-C1-CROSS-QQQ-v1", "IWM": "TF-C1-CROSS-IWM-v1", "SMH": "TF-FAMILY-SMH-C1-v1", "NVDA": "TF-FAMILY-NVDA-C1-v1", "JPM": "TF-FAMILY-JPM-C1-v1"}
# Fixed before reading: each maps a trade to one of two labelled groups.
SPLITS = {
    "direction": lambda t: "long" if t["direction"] > 0 else "short",
    "entry before 11:00": lambda t: "before 11:00" if t["entry_time"][11:16] < "11:00" else "11:00 or later",
    "stop distance": lambda t: "stop under 30 bps" if t["stop_bps"] < 30 else "stop 30 bps or more",
    "first half of session": lambda t: "before 12:45" if t["entry_time"][11:16] < "12:45" else "12:45 or later",
}


def ledger(window, market):
    folder, pattern = WINDOWS[window]
    ident = pattern.format(m=market) if pattern else LATER_ID[market]
    path = BASE / folder / "runs" / ident / "trades.csv"
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    out = []
    for r in rows:
        entry, stop = float(r["entry"]), float(r["initial_stop"])
        out.append({"window": window, "market": market, "session": r["session"], "direction": int(float(r["direction"])), "entry_time": r["entry_time"], "exit_reason": r["exit_reason"], "net_pnl": float(r["net_pnl"]), "net_r": float(r["net_r"]), "stop_bps": abs(entry - stop) / entry * 1e4})
    return out, str(path.relative_to(ROOT)), w.sha(path)


def summarise(trades):
    n = len(trades)
    targets = sum(t["exit_reason"].startswith("TARGET") for t in trades)
    return {"trades": n, "net_usd": sum(t["net_pnl"] for t in trades), "mean_r": sum(t["net_r"] for t in trades) / n if n else None, "target_rate": targets / n if n else None}


def main():
    trades, sources = [], {}
    for window in WINDOWS:
        for m in MARKETS:
            rows, path, digest = ledger(window, m)
            trades += rows
            sources[path] = digest
    result = {"source_ledgers": sources, "trades": len(trades), "by_window": {k: summarise([t for t in trades if t["window"] == k]) for k in WINDOWS}, "splits": {}}
    for name, fn in SPLITS.items():
        table = {}
        for t in trades:
            table.setdefault(fn(t), {}).setdefault(t["window"], []).append(t)
        cells = {g: {wdw: summarise(v) for wdw, v in by.items()} for g, by in table.items()}
        groups = sorted(cells)
        # Consistent: the same group has the higher mean R in both windows.
        better = {wdw: max(groups, key=lambda g: cells[g].get(wdw, {}).get("mean_r") or -9) for wdw in WINDOWS}
        complete = len(groups) == 2 and all(wdw in cells[g] for g in groups for wdw in WINDOWS)
        result["splits"][name] = {"cells": cells, "better_group_by_window": better, "consistent": complete and len(set(better.values())) == 1, "degenerate": not complete,
                                  "positive_in_both_windows": [g for g in groups if all((cells[g].get(wdw) or {}).get("net_usd", 0) > 0 for wdw in WINDOWS)]}
    result["break_even_target_rate_at_2r"] = "About 1 in 3: a 2R win pays two 1R losses, before costs"
    result["classification"] = "Post hoc description of saved development trades. Not a tested modification and not evidence of an edge."
    w.write(OUT / "analysis.json", result)
    money = lambda v: f"{'-' if v < 0 else ''}${abs(v):,.0f}"
    lines = ["# C1 trade analysis: what separated winners from losers", "", f"{len(trades)} saved trades: C1 unchanged on {', '.join(MARKETS)}, in the earlier window (2024-11-04 to 2025-03-14) and the later window (2025-04-14 to 2026-01-02). "
             "Splits were fixed before reading. **Post hoc description, not a tested rule.**", "", "| Window | Trades | Net | Mean R | Target rate |", "|---|---:|---:|---:|---:|"]
    for k, s in result["by_window"].items():
        lines.append(f"| {k} | {s['trades']} | {money(s['net_usd'])} | {s['mean_r']:.3f} | {s['target_rate']:.0%} |")
    for name, split in result["splits"].items():
        lines += ["", f"## {name}: {'degenerate, one group is empty' if split['degenerate'] else 'same group better in both windows' if split['consistent'] else 'better group reverses between windows'}. Positive in both windows: {', '.join(split['positive_in_both_windows']) or 'none'}", "", "| Group | Window | Trades | Net | Mean R | Target rate |", "|---|---|---:|---:|---:|---:|"]
        for g, by in split["cells"].items():
            for wdw in WINDOWS:
                s = by.get(wdw)
                if s:
                    lines.append(f"| {g} | {wdw} | {s['trades']} | {money(s['net_usd'])} | {s['mean_r']:.3f} | {s['target_rate']:.0%} |")
    lines += ["", "A 2R target breaks even at roughly a one-in-three target rate before costs. Source ledgers and their hashes are in `analysis.json`.", ""]
    (OUT / "ANALYSIS.md").write_text("\n".join(lines))
    print(f"✅ {len(trades)} trades. " + "; ".join(f"{k}: {'degenerate' if v['degenerate'] else 'consistent' if v['consistent'] else 'reverses'} {v['better_group_by_window']}, positive in both {v['positive_in_both_windows']}" for k, v in result["splits"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
