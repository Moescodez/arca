#!/usr/bin/env python3
"""Build the market-strategy evidence matrix from saved runs, and verify the pilot.

Reads saved results and admitted snapshots only. Verification recomputes each pilot
preset's evidence chain, audits event order and replays data cut at sample minutes. It
adds no registry row and no new trial. Rows on different execution models or windows are
kept apart. Usage: OMP_NUM_THREADS=1 .venv/bin/python scripts/build_market_strategy_matrix.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_cross_market_pilot as pilot  # noqa: E402
import run_htf_market_study as study  # noqa: E402
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
PILOT, GATE, RECON = BASE / "cross_market_pilot_v1", BASE / "reachable_target_gate_v1", BASE / "native_reconciliation_v2"
OUT = BASE / "market_strategy_matrix_v1"
RESERVED = [["2022-11-01", "2023-10-31", "reserved reclaim evaluation"], ["2023-11-01", "2024-10-31", "reserved MNQ-C1 independent evaluation"], ["2026-07-01", "2026-10-23", "sealed M2K holdout"]]


def tier(stats):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    return "ENOUGH_TRADES_TO_READ"


def row_from(market, family, tf, base, regimes, source, chain=None, extra=None):
    stats = reports.trade_statistics(base["trades"], base["sessions"])
    gap = reports.gap_risk(base["trades"])
    regime = {}
    for t in base["trades"]:
        entry = regime.setdefault(regimes.get(t["session"], "unclassified"), {"trades": 0, "net_usd": 0.0})
        entry["trades"] += 1
        entry["net_usd"] += t["net_pnl"]
    return {"market": market, "strategy": family, "timeframe_minutes": tf, "execution_model": resting.RestingLimitV2Engine.model, "evidence_tier": tier(stats), "validation_status": "DEVELOPMENT RESULT ONLY",
            "net_usd": stats["net_usd"], "gross_usd": stats["gross_usd"], "commission_usd": stats["commission_usd"], "slippage_usd": stats["slippage_usd"], "trades": stats["trades"], "win_rate": stats["win_rate"], "profit_factor": stats["profit_factor"], "expectancy_usd": stats["expectancy_usd"], "expectancy_r": stats["expectancy_r"],
            "average_win_usd": stats["average_win_usd"], "average_loss_usd": stats["average_loss_usd"], "max_drawdown_closed_usd": stats["max_drawdown_closed_usd"], "mean_planned_risk_usd": stats["mean_planned_risk_usd"], "largest_realised_loss_usd": gap["largest_realised_loss_usd"], "trades_over_plan": gap["trades_over_plan"],
            "mean_minutes_in_trade": stats["mean_minutes_in_trade"], "net_without_best_trade_usd": stats["net_without_best_trade_usd"], "by_regime": regime, "exit_reasons": stats["exit_reasons"], "mean_daily_net_ci_95_usd": stats["mean_daily_net_ci_95_usd"], "sign_flip_p_uncorrected": stats["sign_flip_p_uncorrected"],
            "evidence_chain": chain, "trade_records": str(source.relative_to(ROOT)), **(extra or {})}


def build_rows():
    rows = []
    results = w.read(PILOT / "results.json")
    for card in results["cards"]:
        frame = pd.read_pickle(ROOT / "data/equity_pilot_v1" / f"{card['instrument']}.pkl.gz")
        regimes = pilot.session_regimes(frame)
        source = PILOT / "runs" / card["id"] / "base.json"
        rows.append(row_from(card["instrument"], card["family"], card["tf"], w.read(source), regimes, source, card["evidence_chain"],
                             {"asset_class": "Stock or ETF", "same_fills_plus_5_bps_usd": card["same_fill_cost"]["5"]["net_usd"], "same_fills_plus_10_bps_usd": card["same_fill_cost"]["10"]["net_usd"], "holm_p_12": card["holm_p"], "pilot_disposition": card["disposition"],
                              "fill_rules": {k: {"fills": v["fills"], "net_usd": v["net_usd"]} for k, v in card["fill_rules"].items()}}))
    for market in ("MNQ", "MES"):
        info = study.load_binding(market)
        regimes = pilot.session_regimes(pd.read_pickle(ROOT / info["snapshot"]))
        meta = study.MARKETS[market]
        for family in pilot.FAMILIES:
            source = GATE / "runs" / f"TF-GATE-{market}-{family}-5-2R-reachable-target-v1" / "baseline.json"
            base = w.read(source)
            rows.append(row_from(market, family, 5, base, regimes, source, None, {"asset_class": "Futures", "same_fills_plus_2_ticks_usd": reports.same_fill_cost(base["trades"], 2, meta["tick"], meta["point"])["net_usd"]}))
        if market == "MNQ":
            for family in pilot.FAMILIES:
                source = RECON / "runs" / f"TF-RECON-MNQ-{family}-15-2R-resting-limit-v2" / "base.json"
                base = w.read(source)
                rows.append(row_from(market, family, 15, base, regimes, source, None, {"asset_class": "Futures", "same_fills_plus_2_ticks_usd": reports.same_fill_cost(base["trades"], 2, meta["tick"], meta["point"])["net_usd"]}))
    return sorted(rows, key=lambda r: (r["evidence_tier"] != "ENOUGH_TRADES_TO_READ", -r["trades"], -r["net_usd"]))


def verify():
    """Recompute from saved snapshots and compare. A repeat of registered configurations, adding no new trial."""
    results = w.read(PILOT / "results.json")
    v2 = resting.RestingLimitV2Engine
    problems, checked, cuts = [], 0, 0
    admission = w.read(PILOT / "admission.json")
    for ticker, meta in ((t, admission["admissions"][t]) for t in admission["selected"].values()):
        if w.sha(ROOT / meta["snapshot"]) != meta["snapshot_sha256"]:
            problems.append("Snapshot hash: " + ticker)
        frame = pd.read_pickle(ROOT / meta["snapshot"])
        days = sorted(frame.session_end_date.unique())
        info = {"evaluation_sessions": days[pilot.WARMUP_SESSIONS:], "warmup_sessions": days[:pilot.WARMUP_SESSIONS], "roll_sessions": []}
        execution.PRODUCTS[ticker] = pilot.EQUITY_PRODUCT
        data = engine.MinuteData(frame)
        for card in (c for c in results["cards"] if c["instrument"] == ticker):
            config = pilot.preset(ticker, card["family"])
            run = pilot.equity(v2)(data, config, info, product=ticker, retain_events=True).run()
            checked += 1
            if run.chain != card["evidence_chain"]:
                problems.append("Chain differs: " + config["id"])
            saved = w.read(PILOT / "runs" / config["id"] / "base.json")
            if [t["net_pnl"] for t in saved["trades"]] != [t["net_pnl"] for t in run.trades]:
                problems.append("Trades differ: " + config["id"])
            problems += [f"{config['id']}: {p}" for p in engine.audit_events(run.events, 5)[:3]]
        # Data cut at sample minutes must give the same state, so no rule read a later bar.
        config = pilot.preset(ticker, "TREND_PULLBACK")
        sample = [int(frame.index[frame.session_end_date.eq(days[i])][0]) + o for i in (40, 120) for o in (60, 95)]
        cut_cls = pilot.equity(v2)
        for cut in sample:
            full = cut_cls(data, config, info, product=ticker)
            full.step(cut)
            part = cut_cls(engine.MinuteData(frame.iloc[:cut]), config, info, product=ticker)
            part.step(cut)
            cuts += 1
            if full.chain != part.chain:
                problems.append(f"Prefix differs: {ticker} at {cut}")
    return {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "presets_recomputed": checked, "prefix_cuts": cuts}


def eligibility():
    admission = w.read(PILOT / "admission.json")
    registrations = Counter(r.get("instrument") for r in registry.read_registry() if r["event_type"] == "experiment_registration")
    bindings = w.read(study.BINDINGS)
    rows = []
    for t, meta in admission["admissions"].items():
        rows.append({"instrument": t, "asset": "Stock or ETF", "status": "ADMITTED_FOR_PILOT", "first": meta["first_session"], "last": meta["last_session"], "resolution": "1 minute", "adjustment": "Unadjusted, no split in window", "clean_evaluation_sessions": meta["clean_evaluation_sessions"], "excluded_sessions": meta["short_sessions_excluded"],
                     "minutes_with_sub_penny_prices": meta["minutes_with_sub_penny_prices"], "median_dollar_volume_usd": admission["liquidity"][t]["median_dollar_volume_usd"], "provenance": meta["snapshot"], "registrations": registrations.get(t, 0), "cost_model": "$0.005 a share a side, 1 cent slippage on market-type fills"})
    for t, probe in admission["probes"].items():
        status = "SPLIT_IN_WINDOW_NOT_USABLE_UNADJUSTED" if probe["splits_in_window"] else "BARS_CONFIRMED_ON_ONE_DAY_NOT_ADMITTED"
        rows.append({"instrument": t, "asset": "Stock or ETF", "status": status, "probe_day": probe["probe_day"], "splits_in_window": probe["splits_in_window"], "median_dollar_volume_usd": admission["liquidity"].get(t, {}).get("median_dollar_volume_usd"), "registrations": registrations.get(t, 0), "note": "Probe capped at 400 bars including pre-market, so it shows availability, not coverage"})
    for t in ("MNQ", "MES"):
        info = bindings[t]
        rows.append({"instrument": t, "asset": "Futures", "status": info["status"], "first": info["admitted_sessions"][0], "last": info["admitted_sessions"][-1], "resolution": "1 minute", "adjustment": "Contract specific, unadjusted, roll sessions excluded", "clean_evaluation_sessions": len(info["evaluation_sessions"]), "provenance": info["snapshot"], "sha256": info["sha256"], "registrations": registrations.get(t, 0), "reuse": info["reuse"], "cost_model": "$1.22 round turn, 1 or 3 adverse ticks"})
    rows += [{"instrument": t, "asset": "Futures", "status": "BOUND_READ_ONLY" if t in ("NQ", "ES") else "BOUND_TO_TRADE_FIRST_STUDY", "first": "2025-03-17", "last": "2026-01-02", "resolution": "1 minute", "note": "The $250 risk limit leaves minis mostly unfillable" if t in ("NQ", "ES") else "Not run in this pilot", "registrations": registrations.get(t, 0)} for t in ("NQ", "ES", "M2K", "RTY")]
    return rows


def money(v):
    return "n/a" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}"


def report(rows, check, gate):
    lines = ["# Market and strategy evidence matrix, version 1", "", f"Simulated on `{resting.RestingLimitV2Engine.model}`, 2025-04-14 to 2026-01-02, development data. **No row is validated, and none has 30 trades.** Sorted by trade count, so a small positive figure cannot outrank a larger sample.", "",
             f"Verification: {check['verification']}. {check['presets_recomputed']} pilot presets recomputed to the same chains, {check['prefix_cuts']} prefix cuts.", "",
             "| Market | Strategy | TF | Trades | Win | PF | Net | No best trade | Same fills, more cost | DD | Tier |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        cost = f"+10 bps {money(r['same_fills_plus_10_bps_usd'])}" if "same_fills_plus_10_bps_usd" in r else f"+2 ticks {money(r['same_fills_plus_2_ticks_usd'])}"
        lines.append(f"| {r['market']} | {r['strategy']} | {r['timeframe_minutes']}m | {r['trades']} | {(r['win_rate'] or 0):.0%} | {'n/a' if r['profit_factor'] is None else format(r['profit_factor'], '.2f')} | {money(r['net_usd'])} | {money(r['net_without_best_trade_usd'])} | {cost} | {money(r['max_drawdown_closed_usd'])} | {r['evidence_tier']} |")
    lines += ["", "## Modification tested", "", "`REACHABLE_TARGET_GATE_V1`: not adopted. Holm p is 1.0 on every comparison. See `reachable_target_gate_v1/results.json`.", "",
              "## Limits", "", "- Minute bars, simulated fills. Futures and equities use different cost models, so compare direction and behaviour, not dollars.", "- Stock and ETF bars often print sub-penny prices, from off-exchange trades, so a bar's high or low may not be a price a limit order could trade at.", "- Short availability and borrow are assumed. Dividends are not adjusted. 12 pilot, 6 reconciliation and 18 gate presets were added to an already searched library.", ""]
    (OUT / "REPORT.md").write_text("\n".join(lines))


def seal(folder):
    sealed = {str(p.relative_to(folder)): w.sha(p) for p in sorted(folder.rglob("*")) if p.is_file() and p.name != "CHECKSUMS.json"}
    (folder / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    return len(sealed)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = build_rows()
    check = verify()
    gate = w.read(GATE / "results.json")
    w.write(OUT / "matrix.json", {"rows": rows, "verification": check, "reserved_windows_never_opened": RESERVED, "eligibility": eligibility(), "excluded_from_this_matrix": "M2K, RTY and all IOC results, because they use other execution models or windows. The trade-first library and MNQ-C1 are separate evidence.", "created_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    report(rows, check, gate)
    print("verification", check)
    print("sealed", {f.name: seal(f) for f in (PILOT, GATE, RECON, BASE / "native_reconciliation_v1", BASE / "fill_ladder_v1", OUT)})
    return 0 if check["verification"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
