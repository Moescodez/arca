#!/usr/bin/env python3
"""Consolidate saved development results into one strategy-by-market record.

Reads saved files only: no price data, no provider call, no new run, no registry write.
Results on different execution models are labelled and never ranked together. Protected
evaluations appear by name and count, without outcomes. Usage:

    .venv/bin/python scripts/build_strategy_market_record.py
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
OUT = BASE / "strategy_market_record_v1"
WINDOW = "2025-04-14 to 2026-01-02"
EARLIER_WINDOW = "2024-11-04 to 2025-03-14, 67 evaluation sessions"
LIBRARY_FAMILY = {"A": "Breakout and retest", "B": "Trend continuation", "C": "Failed breakout and reclaim"}
HTF_FAMILY = {"OR_RETEST": "Breakout and retest", "TREND_PULLBACK": "Trend continuation", "STRUCTURE_RECLAIM": "Failed breakout and reclaim"}
DEVELOPMENT_PREFIXES = ("development_only", "reused_development", "pilot_development", "additional_development")


def tier(trades):
    if trades < 30:
        return "UNDER_30"
    return "30_TO_99" if trades < 100 else "100_PLUS"


def row(market, asset, family, strategy, tf, model, status, trades, net, stress, stress_kind, source, profit_factor=None, drawdown=None, disposition=None, window=WINDOW, experiment_id=None):
    return {"market": market, "asset_class": asset, "family": family, "strategy": strategy, "experiment_id": experiment_id or strategy, "timeframe": tf, "execution_model": model, "status": status, "trades": trades, "trade_tier": tier(trades), "net_usd": net, "stress_net_usd": stress, "stress_kind": stress_kind, "profit_factor": profit_factor, "max_drawdown_usd": drawdown, "disposition": disposition, "window": window, "validation": "DEVELOPMENT RESULT ONLY", "source": source}


def library():
    rows = []
    path = ROOT / "reports/futures/trade_first/RESEARCH_LEADERBOARD.csv"
    with path.open(newline="") as handle:
        for r in csv.DictReader(handle):
            config = r["config"]
            rows.append(row(r["product"], "Futures", LIBRARY_FAMILY[config[0]], f"{config}: {r['setup_name']}", "1m" if config in ("A1", "A2") else "5m", "trade_first_ioc_atr_limit", "ACTIVE_FOR_ITS_OWN_ORDER_TYPE", int(r["trades"]), float(r["net_profit"]), float(r["stress_net_profit"]), "3 ticks, engine rerun", str(path.relative_to(ROOT)),
                            float(r["profit_factor"]) if r["profit_factor"] else None, float(r["closed_trade_max_drawdown"]), "QUALIFIED_HISTORICAL_CANDIDATE" if r["qualified_historical_candidate"] == "True" else "NOT_QUALIFIED", experiment_id=f"{r['product']}-{config}"))
    return rows


def htf_cards(folder, market):
    path = BASE / folder / "results.json"
    return [row(market, "Futures", HTF_FAMILY[c["config"]["family"]], c["id"], f"{c['config']['tf']}m", "replay_bar_ioc_v1 equivalent", "SUPERSEDED_BY_RESTING_V2", c["trades"], c["net_base_usd"], c["net_3_tick_usd"] if c["trades_3_tick"] else None, "3 ticks, engine rerun, fills change" if c["trades_3_tick"] else "3 ticks, zero fills, untested", str(path.relative_to(ROOT)), c.get("profit_factor"), c.get("closed_trade_drawdown_usd"), c["disposition"]) for c in w.read(path)["cards"]]


def modification_rows():
    path = BASE / "modifications_v1/results.json"
    rows = []
    for c in w.read(path)["cards"]:
        cfg = c["config"]
        market = cfg.get("market") or c["id"].split("-")[3]
        kind = cfg.get("modification", "?")
        status = {"M1_RESTING_LIMIT": "SUPERSEDED_BY_RESTING_V2", "M2_TRAIL_EXIT": "REJECTED_MODIFICATION", "M3_VOLATILITY_GATE": "REJECTED_MODIFICATION", "BASELINE": "COMPARATOR"}.get(kind, kind)
        rows.append(row(market, "Futures", HTF_FAMILY[cfg["family"]], c["id"], f"{cfg['tf']}m", "m1_resting_limit" if kind == "M1_RESTING_LIMIT" else "replay_bar_ioc_v1 equivalent", status, c["trades"], c["net_base_usd"], c["net_3_tick_usd"], "3 ticks, engine rerun", str(path.relative_to(ROOT)), None, None, c["disposition"]))
    return rows


def current_engine_rows():
    path = BASE / "market_strategy_matrix_v1/matrix.json"
    rows = []
    for r in w.read(path)["rows"]:
        stress = r.get("same_fills_plus_10_bps_usd", r.get("same_fills_plus_2_ticks_usd"))
        kind = "Same fills +10 bps per side" if "same_fills_plus_10_bps_usd" in r else "Same fills +2 ticks per side"
        rows.append(row(r["market"], r["asset_class"], HTF_FAMILY[r["strategy"]], f"HTF {r['strategy']}", f"{r['timeframe_minutes']}m", r["execution_model"], "ACTIVE", r["trades"], r["net_usd"], stress, kind, r["trade_records"], r["profit_factor"], r["max_drawdown_closed_usd"], r.get("pilot_disposition") or r["evidence_tier"], experiment_id=Path(r["trade_records"]).parent.name))
    return rows


def c1_rows():
    path = BASE / "c1_cross_market_v1/results.json"
    return [row(c["ticker"], "ETF", "Failed breakout and reclaim", "C1 unchanged: prior-session sweep and reclaim", "5m", "trade_first_ioc_atr_limit", "ACTIVE_FOR_ITS_OWN_ORDER_TYPE", c["statistics"]["trades"], c["statistics"]["net_usd"], c["same_fill_cost"]["5"]["net_usd"], "Same fills +5 bps per side", str(path.relative_to(ROOT)), c["statistics"]["profit_factor"], c["statistics"]["max_drawdown_closed_usd"], c["disposition"], experiment_id=c["id"]) for c in w.read(path)["cards"]]


def family_rows():
    """The families batch, new configurations only. Its reused C1 cells are already in c1_rows."""
    path = BASE / "cross_market_families_v1/results.json"
    if not path.exists():
        return []
    asset = {"SPY": "ETF", "QQQ": "ETF", "IWM": "ETF", "SMH": "ETF", "NVDA": "Stock", "JPM": "Stock"}
    return [row(c["market"], asset[c["market"]], c["family"], f"{c['setup']} unchanged", "1m" if c["setup"] == "A2" else "5m", "trade_first_ioc_atr_limit", "ACTIVE_FOR_ITS_OWN_ORDER_TYPE", c["statistics"]["trades"], c["statistics"]["net_usd"], c["same_fill_cost"]["2"]["net_usd"], "Same fills +2 bps per side", str(path.relative_to(ROOT)), c["statistics"]["profit_factor"], c["statistics"]["max_drawdown_closed_usd"], c["disposition"], experiment_id=c["id"]) for c in w.read(path)["cards"] if not c["reused"]]


def earlier_rows():
    """C1 unchanged on the same six markets over 2024-11-04 to 2025-03-14."""
    path = BASE / "c1_earlier_window_v1/results.json"
    if not path.exists():
        return []
    asset = {"SPY": "ETF", "QQQ": "ETF", "IWM": "ETF", "SMH": "ETF", "NVDA": "Stock", "JPM": "Stock"}
    return [row(c["market"], asset[c["market"]], c["family"], "C1 unchanged, 2024-11-04 to 2025-03-14", "5m", "trade_first_ioc_atr_limit", "ACTIVE_FOR_ITS_OWN_ORDER_TYPE", c["statistics"]["trades"], c["statistics"]["net_usd"], c["same_fill_cost"]["2"]["net_usd"], "Same fills +2 bps per side", str(path.relative_to(ROOT)), c["statistics"]["profit_factor"], c["statistics"]["max_drawdown_closed_usd"], c["disposition"], window=EARLIER_WINDOW, experiment_id=c["id"]) for c in w.read(path)["cards"]]


def native_rows():
    latest = {}
    for e in registry.read_registry():
        if e["event_type"] in ("experiment_outcome", "experiment_outcome_correction"):
            latest[e.get("experiment_id")] = e
    rows = []
    for e in registry.read_registry():
        if e["event_type"] != "experiment_registration" or not str(e["strategy_id"]).startswith("tv-orb15") or not str(e.get("dataset_partition")).startswith("development_only"):
            continue
        outcome = (latest.get(e["experiment_id"]) or {}).get("outcome") or {}
        trades = outcome.get("trades")
        if not trades:
            continue
        sid = e["strategy_id"]
        family = "Failed breakout and reclaim" if "reclaim" in sid else "Breakout and retest"
        rows.append(row(str(e["instrument"]).replace("CME_MINI:", "").replace("1!", ""), "Futures", family, sid, "1m" if "-1m-" in sid else "5m", "tradingview_native", "NATIVE_CANNOT_SUPPORT_PROMOTION", trades, outcome.get("net_pnl_usd"), None, "See native report", "reports/futures/tradingview_orb15/COMPLETED_MATRIX_REPORT.md", outcome.get("profit_factor"), outcome.get("max_drawdown_usd"), outcome.get("status")))
    return rows


def receipt(folder):
    path = BASE / folder / "verification.json"
    return f"{w.read(path)['verification']} ({folder}/verification.json)" if path.exists() else None


def seal(folder):
    """Checks a study's CHECKSUMS.json against its files now. Reads hashes only."""
    path = (BASE / folder if not folder.startswith("reports/") else ROOT / folder) / "CHECKSUMS.json"
    if not path.exists():
        return "No seal"
    sealed = json.loads(path.read_text())
    sealed = sealed.get("files", sealed) if isinstance(sealed, dict) else {}
    where = lambda name: ROOT / name if name.startswith("reports/") else path.parent / name  # Older seals list repository paths.
    bad = [name for name, digest in sealed.items() if isinstance(digest, str) and (not where(name).exists() or w.sha(where(name)) != digest)]
    return f"Seal intact, {len(sealed)} files" if not bad else f"SEAL BROKEN: {len(bad)} of {len(sealed)} files differ"


def annotate(rows):
    """Reproducibility, native comparison, independent status and currency, from saved receipts only."""
    proof = {"trade_first/RESEARCH_LEADERBOARD.csv": f"Frozen library ({seal('reports/futures/trade_first')}). MNQ A2, B3 and C1 reproduced trade for trade on 2026-11-02 (cross_market_families_v1/preflight.json)",
             "mnq_htf_v2": receipt("mnq_htf_v2"), "mes_htf_v2": receipt("mes_htf_v2"), "modifications_v1": receipt("modifications_v1"),
             "market_strategy_matrix_v1": f"{seal('market_strategy_matrix_v1')}. Pilot evidence chains and 16 prefix cuts checked", "cross_market_pilot_v1": f"{seal('cross_market_pilot_v1')}. Evidence chains and 16 prefix cuts checked",
             "reachable_target_gate_v1": seal("reachable_target_gate_v1"), "native_reconciliation_v2": seal("native_reconciliation_v2"),
             "c1_cross_market_v1": f"{seal('c1_cross_market_v1')}. Ledgers checked by arithmetic in cross_market_families_v1/verification.json", "cross_market_families_v1": f"{receipt('cross_market_families_v1')}, {seal('cross_market_families_v1')}", "c1_earlier_window_v1": f"{receipt('c1_earlier_window_v1')}, {seal('c1_earlier_window_v1')}",
             "tradingview_orb15": "Native TradingView report. Unresolved look-ahead warning"}
    for r in rows:
        r["reproducibility"] = next((v for k, v in proof.items() if k in r["source"]), "No receipt on file")
        native = r["execution_model"] == "tradingview_native"
        mnq_v2 = r["market"] == "MNQ" and r["execution_model"] == "replay_resting_limit_v2"
        r["native_comparison"] = "Is the native result" if native else "v2 matches 56 of 56 local MNQ trades on entry time, 2 native-only from the 15:30 hourly stub (native_reconciliation_v2)" if mnq_v2 else "No native comparison"
        mnq_c1 = r["experiment_id"] == "MNQ-C1"
        r["independent_validation"] = "Frozen preregistration TF-MNQ-C1-INDEPENDENT-01, never executed: blocked on official CME hours" if mnq_c1 else "None"
        r["current"] = not r["status"].startswith(("SUPERSEDED", "REJECTED"))
    return rows


def persistence(rows):
    """The same rules, same market, two separate windows. The only cross-period evidence on file."""
    # The families batch holds all six later C1 cells, reused ones included, under the same category rule as the earlier window.
    path = BASE / "cross_market_families_v1/results.json"
    later = {c["market"]: c for c in w.read(path)["cards"] if c["setup"] == "C1"} if path.exists() else {}
    earlier = {r["market"]: r for r in rows if r["window"] == EARLIER_WINDOW}
    return [{"market": m, "strategy": "C1 unchanged", "earlier_trades": earlier[m]["trades"], "earlier_net_usd": earlier[m]["net_usd"], "earlier_disposition": earlier[m]["disposition"],
             "later_trades": later[m]["statistics"]["trades"], "later_net_usd": later[m]["statistics"]["net_usd"], "later_disposition": later[m]["disposition"], "positive_in_both": earlier[m]["net_usd"] > 0 and later[m]["statistics"]["net_usd"] > 0} for m in earlier if m in later]


def protected_summary():
    rows = [e for e in registry.read_registry() if e["event_type"] == "experiment_registration"]
    other = Counter(str(e.get("dataset_partition")) for e in rows if not str(e.get("dataset_partition")).startswith(DEVELOPMENT_PREFIXES))
    return {"registrations_outside_development": dict(other), "note": "Names and counts only. These outcomes were not opened for this record.",
            "blocked_without_results": {"Equity ORB15 stage one": "120 registered, 0 run. Blocked on data", "MNQ-C1 independent evaluation": "Never executed. Blocked on official CME hours"},
            "reserved_windows": [[a, b] for a, b, _ in __import__("src.data_acquisition.protected", fromlist=["windows"]).windows("index")]}


COVERAGE = [
    ("MNQ", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 179, "Heavily studied", "Admitted"), ("MES", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 179, "Heavily studied", "Admitted"), ("M2K", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 174, "Heavily studied", "Admitted"),
    ("NQ", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 179, "Studied. $250 risk leaves it mostly unfillable", "Read only"), ("ES", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 179, "Studied. $250 risk leaves it mostly unfillable", "Read only"), ("RTY", "Futures", "1m, contract specific", "2025-03-17 to 2026-01-02", 179, "Association studies and native only", "Read only"),
    ("SPY", "ETF", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 179, "HTF pilot, C1, A2, B3", "Admitted"), ("QQQ", "ETF", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 179, "C1, A2, B3", "Admitted"), ("IWM", "ETF", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 179, "C1, A2, B3", "Admitted"), ("SMH", "ETF", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 177, "HTF pilot, C1, A2, B3", "Admitted"),
    ("NVDA", "Stock", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 179, "HTF pilot, C1, A2, B3", "Admitted"), ("JPM", "Stock", "1m, unadjusted, no split", "2025-03-17 to 2026-01-02", 178, "HTF pilot, C1, A2, B3", "Admitted"),
] + [(m, a, "1m, unadjusted, no split", "2024-11-04 to 2025-03-14", n, "C1 only", "Admitted for c1_earlier_window_v1") for m, a, n in (("SPY", "ETF", 67), ("QQQ", "ETF", 67), ("IWM", "ETF", 67), ("SMH", "ETF", 65), ("NVDA", "Stock", 67), ("JPM", "Stock", 66))]
NOT_ADMITTED = {"AMD, AVGO, MU, TSM, TSLA, PLTR, XOM, SOXL, SOXS, XLF, XLV": "Bars confirmed on one probe day, then not downloaded or admitted", "XLE": "Split in the window, so unadjusted bars are not usable as they stand"}


def answers(rows, cross):
    """What was tested, found, uncertain and next, computed from the rows. No figure is typed in."""
    current = [r for r in rows if r["current"] and r["execution_model"] != "tradingview_native"]
    robust = [r for r in current if r["trades"] >= 30 and (r["net_usd"] or 0) > 0 and (r["stress_net_usd"] or 0) > 0]
    both = [c["market"] for c in cross if c["positive_in_both"]]
    return {"tested": f"{len(rows)} result rows from {len({r['source'] for r in rows})} saved studies, {len({r['market'] for r in rows})} markets, {len({r['family'] for r in rows})} strategy families, on {len({r['execution_model'] for r in rows})} execution models",
            "found": [f"{r['market']} {r['strategy'][:40]} ({r['execution_model']}): {r['trades']} trades, net ${r['net_usd']:,.0f}, stress ${r['stress_net_usd']:,.0f} ({r['stress_kind']}), window {r['window']}" for r in sorted(robust, key=lambda r: -r["net_usd"])],
            "persistence": f"C1 unchanged was tested on {len(cross)} stock and ETF markets in two separate windows. Positive in both: {', '.join(both) or 'none'}. The fixed batch rule for the earlier window returned DOES_NOT_HOLD",
            "uncertain": ["Every row is a development result on dates already studied. None is independently validated", "Fills are simulated from 1-minute bars. Real queue position, spread and borrow are unmeasured",
                          "Most rows have under 30 trades", "Native TradingView results carry an unresolved look-ahead warning and cannot support promotion"],
            "next": "MNQ-C1's frozen independent evaluation (TF-MNQ-C1-INDEPENDENT-01), blocked on official CME hours. No new stock or ETF C1 test is justified: picking the markets positive in both windows would be selection after the fact"}


def m3_rows():
    """TF-M3-VWAP-STRETCH-v1, the M3 pilot: six markets in two windows, resting-limit v2."""
    path = BASE / "m3_vwap_stretch_pilot_v1/results.json"
    if not path.exists():
        return []
    results = w.read(path)
    asset = {"NVDA": "Stock", "JPM": "Stock", "SMH": "ETF", "QQQ": "ETF", "IWM": "ETF", "MES": "Futures"}
    windows = {"H": "2025-09-02 to 2026-01-02, held back from the M3 survey", "E": "2024-12-03 to 2025-03-14"}
    out = []
    for key, c in results["cells"].items():
        market, window = key.split("_")
        s1, s3 = c["slip1"], c["slip3"]
        out.append(row(market, asset[market], "VWAP stretch reversion", f"TF-M3-VWAP-STRETCH-v1 ({'ES bars, MES economics' if market == 'MES' and window == 'E' else market})", "1m / 30m",
                       "replay_resting_limit_v2", "ACTIVE_FOR_ITS_OWN_ORDER_TYPE", s1["trades"], s1["net"], s3["net"], "3 ticks per side", str(path.relative_to(ROOT)),
                       s1.get("profit_factor"), s1.get("max_drawdown"), results["decision"]["verdict"], window=windows[window], experiment_id=f"TF-M3-VWAP-STRETCH-v1-{market}-{window}"))
    return out


def main():
    rows = annotate(library() + htf_cards("mnq_htf_v2", "MNQ") + htf_cards("mes_htf_v2", "MES") + modification_rows() + current_engine_rows() + c1_rows() + family_rows() + earlier_rows() + native_rows() + m3_rows())
    groups = {}
    for r in rows:
        groups.setdefault(r["execution_model"], []).append(r)
    readable = [r for r in rows if r["trade_tier"] == "100_PLUS" and r["current"]]
    registrations = [e for e in registry.read_registry() if e["event_type"] == "experiment_registration"]
    cross = persistence(rows)
    summary = answers(rows, cross)
    record = {"created_at": datetime.now(timezone.utc).isoformat(), "rows": rows, "row_count": len(rows), "counts_by_model": {k: len(v) for k, v in groups.items()}, "counts_by_tier": dict(Counter(r["trade_tier"] for r in rows)), "registrations_total": len(registrations), "coverage": [dict(zip(("market", "asset", "data", "dates", "evaluation_sessions", "research_used", "status"), c)) for c in COVERAGE], "not_admitted": NOT_ADMITTED, "protected": protected_summary(),
              "persistence": cross, "answers": summary,
              "association_studies": {"Advanced price action, RTY and M2K": "0 of 48 level and EMA comparisons survive Holm. Candlestick and chart-pattern comparisons added, none qualified", "NQ discovery": "0 associations cleared the gates", "RTY discovery": "0 Holm-robust associations", "EMA20 retest, ES NQ RTY": "Not supported", "EMA50 reclaim, ES NQ RTY": "Not replicated"}, "classification": "DEVELOPMENT RESULT ONLY. Nothing here is validated."}
    w.write(OUT / "record.json", record)
    money = lambda v: "n/a" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}"
    lines = ["# Strategy-by-market record, version 1", "", f"**The authoritative index of development results.** {len(rows)} result rows from saved evidence, across {len(registrations)} registered trials. **Nothing here is validated.** Compare only inside one execution model.", "",
             "## Where the research stands", "", f"- **Tested:** {summary['tested']}.", f"- **Current rows with at least 30 trades, positive net and positive stress:** {len(summary['found'])}."] + [f"    - {x}." for x in summary["found"]] + [
             f"- **Across periods:** {summary['persistence']}.", "- **Uncertain:** " + "; ".join(summary["uncertain"]) + ".", f"- **Next:** {summary['next']}.", "",
             "## Same rules, two windows", "", "| Market | Strategy | Earlier trades | Earlier net | Earlier category | Later trades | Later net | Later category |", "|---|---|---:|---:|---|---:|---:|---|"]
    lines += [f"| {c['market']} | {c['strategy']} | {c['earlier_trades']} | {money(c['earlier_net_usd'])} | {c['earlier_disposition']} | {c['later_trades']} | {money(c['later_net_usd'])} | {c['later_disposition']} |" for c in cross]
    lines += ["", "## Current rows with 100 or more trades", "", "| Market | Experiment | Model | Window | Trades | Net | Stress | Stress kind | Status | Reproducibility |", "|---|---|---|---|---:|---:|---:|---|---|---|"]
    for r in sorted(readable, key=lambda r: -r["trades"]):
        lines.append(f"| {r['market']} | {r['experiment_id'][:40]} | {r['execution_model']} | {r['window']} | {r['trades']} | {money(r['net_usd'])} | {money(r['stress_net_usd'])} | {r['stress_kind']} | {r['disposition']} | {(r['reproducibility'] or '')[:60]} |")
    lines += ["", "## Data coverage", "", "| Market | Asset | Data | Dates | Evaluation sessions | Research used | Status |", "|---|---|---|---|---:|---|---|"]
    lines += [f"| {' | '.join(str(x) for x in c)} |" for c in COVERAGE]
    lines += ["", "Not admitted: " + "; ".join(f"{k}: {v}" for k, v in NOT_ADMITTED.items()) + ".", "", "## Rows and tiers", "", f"By model: {record['counts_by_model']}. By trades: {record['counts_by_tier']}. Current: {sum(r['current'] for r in rows)}, superseded or rejected: {sum(not r['current'] for r in rows)}.", "",
              "Every row, with its experiment identity, window, source, reproducibility receipt, native comparison and independent-validation status, is in `record.json`.", ""]
    (OUT / "RECORD.md").write_text("\n".join(lines))
    print(f"✅ {len(rows)} rows. {record['counts_by_model']}. {record['counts_by_tier']}. Robust current rows: {len(summary['found'])}. Positive in both windows: {[c['market'] for c in cross if c['positive_in_both']]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
