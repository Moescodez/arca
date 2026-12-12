#!/usr/bin/env python3
"""Leaderboard and trade-level report for `cross_market_families_v1`, from saved files only.

Reads the batch results, verification and ledgers, and the frozen library's futures rows
on the same engine for context. Runs nothing and writes no registry row. Usage:

    .venv/bin/python scripts/report_cross_market_families.py
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
OUT = BASE / "cross_market_families_v1"
C1_DIR = BASE / "c1_cross_market_v1"
LIBRARY = ROOT / "reports/futures/trade_first/RESEARCH_LEADERBOARD.csv"
ORDER = {"FURTHER_TESTING_JUSTIFIED": 0, "EXPLORATORY_CANDIDATE": 1, "INSUFFICIENT_SAMPLE": 2, "FAILED_ECONOMIC_HYPOTHESIS": 3}


def money(v):
    return "n/a" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}"


def saved_base(card):
    return w.read((C1_DIR if card["reused"] else OUT) / "runs" / card["id"] / "base.json")


def coverage(card):
    """How much of the window a cell really traded. The account floor can end trading early."""
    base = saved_base(card)
    days = [s["session"] for s in base["sessions"]]
    last = base["trades"][-1]["session"] if base["trades"] else None
    active = days.index(last) + 1 if last else 0
    refused = sum(1 for d in base["decisions"] if d.get("disposition") == "RISK_OR_LIQUIDITY_CAP")
    return {"sessions_until_last_trade": active, "sessions": len(days), "refused_by_sizing": refused, "stopped_early_by_floor": active < .9 * len(days) and refused > 0}


def futures_context():
    rows = []
    with LIBRARY.open(newline="") as handle:
        for r in csv.DictReader(handle):
            if r["config"] in ("A2", "B3", "C1") and r["product"] in ("MNQ", "MES", "M2K"):
                rows.append({"market": r["product"], "setup": r["config"], "trades": int(r["trades"]), "net_usd": float(r["net_profit"]), "stress_net_usd": float(r["stress_net_profit"])})
    return rows


def main():
    results = w.read(OUT / "results.json")
    verification = w.read(OUT / "verification.json")
    preflight = w.read(OUT / "preflight.json")
    cards = sorted(results["cards"], key=lambda c: (ORDER[c["disposition"]], -c["statistics"]["trades"]))
    for c in cards:
        c["coverage"] = coverage(c)
    rows = [{"market": c["market"], "family": c["family"], "setup": c["setup"], "disposition": c["disposition"], "reused": c["reused"], "trades": c["statistics"]["trades"], "net_usd": c["statistics"]["net_usd"], "expectancy_usd": c["statistics"]["expectancy_usd"], "expectancy_r": c["statistics"]["expectancy_r"],
             "win_rate": c["statistics"]["win_rate"], "profit_factor": c["statistics"]["profit_factor"], "max_drawdown_usd": c["statistics"]["max_drawdown_closed_usd"], "net_without_best_trade_usd": c["statistics"]["net_without_best_trade_usd"], "same_fills_plus_2_bps_usd": c["same_fill_cost"]["2"]["net_usd"],
             "same_fills_plus_5_bps_usd": c["same_fill_cost"]["5"]["net_usd"], "breakeven_extra_bps_per_side": c["breakeven_extra_bps_per_side"], "fills_1_cent": c["fill_eligibility"]["fills_1_cent"], "fills_3_cents": c["fill_eligibility"]["fills_3_cents"], "net_3_cents_usd": c["fill_eligibility"]["net_3_cents_usd"], "thirds_net_usd": c["thirds_net_usd"],
             "positive_months": f"{c['positive_months']} of {c['active_months']}", "holm_p_15": c.get("holm_p_15"), "bonferroni_p_all_registered": c.get("bonferroni_p_all_registered"), "ambiguous_minutes": c["d1"]["ambiguous_trades"], "coverage": c["coverage"], "ledger": c["ledger"], "ledger_sha256": c["ledger_sha256"]} for c in cards]
    family = {}
    for c in cards:
        f = family.setdefault(c["setup"], {"family": c["family"], "trades": 0, "net_usd": 0.0, "long_usd": 0.0, "short_usd": 0.0, "exits": {}})
        f["trades"] += c["statistics"]["trades"]
        f["net_usd"] += c["statistics"]["net_usd"]
        f["long_usd"] += c["statistics"]["long"]["net_usd"]
        f["short_usd"] += c["statistics"]["short"]["net_usd"]
        for k, v in c["mechanics"]["by_exit"].items():
            e = f["exits"].setdefault(k, {"trades": 0, "net_usd": 0.0})
            e["trades"] += v["trades"]
            e["net_usd"] += v["net_usd"]
    c1 = [c for c in cards if c["setup"] == "C1"]
    daily = {c["market"]: {s["session"]: s["net_pnl"] for s in saved_base(c)["sessions"]} for c in c1}
    common = sorted(set.intersection(*[set(v) for v in daily.values()]))
    matrix = np.array([[daily[m][d] for d in common] for m in daily])
    pooled = matrix.sum(axis=0)
    correlations = np.corrcoef(matrix)
    off = correlations[~np.eye(len(daily), dtype=bool)]
    c1_pool = {"markets": list(daily), "sessions": len(common), "pooled_mean_daily_usd": float(pooled.mean()), "pooled_t": float(pooled.mean() / pooled.std(ddof=1) * np.sqrt(len(common))), "daily_correlation_range": [float(off.min()), float(off.max())]}
    record = {"rows": rows, "family_totals": family, "c1_pooled": c1_pool, "futures_context_same_engine": futures_context(), "verification": {k: verification[k] for k in ("verification", "new_recomputed", "trades_checked_by_arithmetic", "problems")},
              "preflight": {"reference_reproduced": preflight["passed"], "licensing": preflight["licensing"], "shorts": preflight["shorts"], "costs": preflight["costs"]}, "registered_trials_in_all": results["registered_trials_including_this_batch"], "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]}
    w.write(OUT / "leaderboard.json", record)
    lines = ["# Market-by-strategy leaderboard: `cross_market_families_v1`", "",
             f"Frozen trade-first engine, rules unchanged, 2025-04-14 to 2026-01-02. 15 new configurations and 3 reused C1 results. Verification {verification['verification']}: {verification['new_recomputed']} recomputed identically and {verification['trades_checked_by_arithmetic']} trades checked by arithmetic. "
             f"Development results only, after {results['registered_trials_including_this_batch']} registered trials, mostly on these dates. **Nothing here is evidence of an edge.**", "",
             "| Market | Family | Category | Trades | Net | Expectancy | PF | Max DD | Without best | Same fills +2 bps | 3 cents (fills) | Active sessions | Ledger |", "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        cov = r["coverage"]
        lines.append(f"| {r['market']} | {r['family']}{' (reused)' if r['reused'] else ''} | {r['disposition']} | {r['trades']} | {money(r['net_usd'])} | {money(r['expectancy_usd'])}, {r['expectancy_r']:.2f}R | {(r['profit_factor'] or 0):.2f} | {money(r['max_drawdown_usd'])} | {money(r['net_without_best_trade_usd'])} | "
                     f"{money(r['same_fills_plus_2_bps_usd'])} | {money(r['net_3_cents_usd'])} ({r['fills_3_cents']}) | {cov['sessions_until_last_trade']} of {cov['sessions']}{' floor' if cov['stopped_early_by_floor'] else ''} | [trades](../../../../{r['ledger']}) |")
    lines += ["", "\"floor\": the account model's loss limit stopped new trades early, so later sessions were never traded.", "", "## By family", "", "| Family | Trades | Net | Long | Short | Stops | Targets | Forced flats |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for code, f in family.items():
        ex = f["exits"]
        target = sum(v["net_usd"] for k, v in ex.items() if k.startswith("TARGET") or k == "TRAIL_STOP")
        lines.append(f"| {f['family']} | {f['trades']} | {money(f['net_usd'])} | {money(f['long_usd'])} | {money(f['short_usd'])} | {money(sum(v['net_usd'] for k, v in ex.items() if 'STOP' in k and k != 'TRAIL_STOP'))} | {money(target)} | {money(ex.get('FORCED_FLAT_1555', {}).get('net_usd', 0))} |")
    lines += ["", f"C1 pooled across six markets: {c1_pool['sessions']} sessions, mean {money(c1_pool['pooled_mean_daily_usd'])} a day, t {c1_pool['pooled_t']:.2f}, daily correlation between markets {c1_pool['daily_correlation_range'][0]:.2f} to {c1_pool['daily_correlation_range'][1]:.2f}. Not adjusted for the trials behind it.", "",
              "Same engine on futures, from the frozen library: " + ", ".join(f"{r['market']} {r['setup']} {money(r['net_usd'])} ({r['trades']})" for r in record["futures_context_same_engine"]) + ".", "",
              "Reproduce: `scripts/run_cross_market_families.py --verify`. Evidence: `results.json`, `verification.json`, `preflight.json`, `leaderboard.json`.", ""]
    (OUT / "LEADERBOARD.md").write_text("\n".join(lines))
    sealed = {str(p.relative_to(OUT)): w.sha(p) for p in sorted(OUT.rglob("*")) if p.is_file() and p.name != "CHECKSUMS.json"}
    (OUT / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ {len(rows)} rows, sealed {len(sealed)} files. C1 pooled t {c1_pool['pooled_t']:.2f}. Floor-stopped: {[r['market'] + ' ' + r['setup'] for r in rows if r['coverage']['stopped_early_by_floor']]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
