#!/usr/bin/env python3
"""Measure what MNQ-C1's 115 saved trades would have cost, from quotes and trades.

Keeps every signal, size, stop and target as saved, and replaces only the assumed fills.
A marketable entry pays the quoted ask or bid. A stop fills at the opposing quote when a
trade first reaches it. A target needs a trade one tick through it. The 15:55 flat pays
the opposing quote. Requests touch only each trade's entry instant and exit minute, on
development dates. Quote-based costs are still not real fills: queue position and
latency are unknown. Usage:

    .venv/bin/python scripts/measure_c1_costs.py --plan
    .venv/bin/python scripts/measure_c1_costs.py --check
    OMP_NUM_THREADS=1 .venv/bin/python scripts/measure_c1_costs.py --run
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_cross_market_pilot as pilot  # noqa: E402
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

RESULTS = ROOT / "reports/futures/trade_first/micro_extension_v1/results/MNQ/C1/slip1"
OUT = ROOT / "reports/futures/claude_research/c1_cost_measurement_v1"
RAW = ROOT / "data/mnq_c1_cost_v1/raw"
TICK, POINT, FEE = .25, 2., 1.22
SPACING_SECONDS = .25
MIN_MEASURED = 100
LAST_DEVELOPMENT_DAY = "2026-01-02"
STALE_QUOTE_SECONDS = 5
MAX_OUTSIDE_BAR_SHARE = .01
CONFIG_ID = "TF-C1-COST-MNQ-v1"
HYPOTHESIS = "MNQ-C1 keeps a positive net when its assumed fills are replaced by quoted prices and trade sequence at each saved trade."
DECISION_RULE = ("INCONCLUSIVE if fewer than 100 of 115 trades can be measured, or if more than 1% of checked trade prices fall outside the saved minute bar, which would mean the price units differ. DROP_RECOMMENDED if measured net is zero or less. FRAGILE if measured net is positive but zero or less with 1 more tick per side on the same fills. "
                 "SURVIVES_COST_CHECK if positive at both. No rule, signal, stop or target changes on this result. Surviving is not validation: it only justifies spending the independent test.")
ENTRY_CANCELLED = "CANCELLED_AT_MEASURED_PRICE"


def utc_iso(iso):
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_saved():
    """Saved trades joined to each signal's limit. Nothing here opens new data."""
    with (RESULTS / "trades.csv").open(newline="") as handle:
        trades = list(csv.DictReader(handle))
    with (RESULTS / "decisions.csv").open(newline="") as handle:
        limits = {row["signal_time"]: float(row["limit"]) for row in csv.DictReader(handle) if row.get("disposition") == "FILLED"}
    rows = []
    for t in trades:
        if t["session"] > LAST_DEVELOPMENT_DAY:
            raise SystemExit("⚠️ A trade falls outside the development window")
        rows.append({"session": t["session"], "contract": t["contract"], "direction": int(t["direction"]), "signal_time": t["signal_time"], "entry_time": t["entry_time"], "exit_time": t["exit_time"], "entry": float(t["entry"]), "stop": float(t["initial_stop"]), "target": float(t["target"]) if t["target"] else None,
                     "exit": float(t["exit"]), "exit_reason": t["exit_reason"], "quantity": int(t["quantity"]), "net_pnl": float(t["net_pnl"]), "limit": limits[t["signal_time"]]})
    return rows


def measure_trade(trade, entry_quote, minute_trades, quote_at):
    """Pure measurement of one trade. `quote_at(ns)` returns the quote standing at that exchange time."""
    d, qty = trade["direction"], trade["quantity"]
    flags = []
    if entry_quote is None:
        return {"status": "UNMEASURED", "reason": "No entry quote", "flags": flags}
    ask, bid = entry_quote["ask_price"], entry_quote["bid_price"]
    if not ask or not bid or ask < bid:
        return {"status": "UNMEASURED", "reason": "Unusable entry quote", "flags": flags}
    entry = ask if d == 1 else bid
    size = entry_quote["ask_size"] if d == 1 else entry_quote["bid_size"]
    if size is not None and size < qty:
        flags.append("QUOTE_SIZE_BELOW_ORDER")
    spread_ticks = (ask - bid) / TICK
    base = {"entry_measured": entry, "entry_model": trade["entry"], "entry_cost_ticks_vs_model": d * (entry - trade["entry"]) / TICK, "entry_spread_ticks": spread_ticks, "flags": flags}
    if d * (entry - trade["limit"]) > 1e-9:
        return {"status": ENTRY_CANCELLED, **base}
    stop, target, reason = trade["stop"], trade["target"], trade["exit_reason"]
    if reason.startswith("FORCED_FLAT"):
        when = None
        exit_kind = "FLAT"
    else:
        hit_stop = next((t for t in minute_trades if d * (t["price"] - stop) <= 1e-9), None)
        hit_target = next((t for t in minute_trades if target is not None and d * (t["price"] - target) >= TICK - 1e-9), None)
        if hit_stop is None and hit_target is None:
            return {"status": "UNMEASURED", "reason": "No trade reached the exit level in the saved exit minute", **base}
        stop_first = hit_stop is not None and (hit_target is None or hit_stop["timestamp"] <= hit_target["timestamp"])
        exit_kind = "STOP" if stop_first else "TARGET"
        when = hit_stop["timestamp"] if stop_first else hit_target["timestamp"]
        if (exit_kind == "STOP") != (reason in ("STOP", "GAP_STOP") or "LIQUIDATION" in reason):
            flags.append("SEQUENCE_DIFFERS_FROM_MODEL")
    if exit_kind == "TARGET":
        exit_price = target
        exit_cost = 0.0
    else:
        standing = quote_at(when) if when is not None else quote_at(trade["exit_time"])
        if standing is None or not standing["bid_price"] or not standing["ask_price"]:
            return {"status": "UNMEASURED", "reason": "No exit quote", **base}
        exit_price = standing["bid_price"] if d == 1 else standing["ask_price"]
        reference = stop if exit_kind == "STOP" else exit_price
        exit_cost = d * (reference - exit_price) / TICK
    gross = d * (exit_price - entry) * POINT * qty
    return {"status": "MEASURED", **base, "exit_kind": exit_kind, "exit_measured": exit_price, "exit_model": trade["exit"], "exit_slippage_ticks_past_stop": exit_cost if exit_kind == "STOP" else None, "gross_usd": gross, "fees_usd": FEE * qty, "net_usd": gross - FEE * qty, "net_model_usd": trade["net_pnl"], "quantity": qty, "session": trade["session"]}


def quote_age_seconds(quote, iso):
    """How old the standing quote is at the time it was asked for. Exchange time is in nanoseconds."""
    return datetime.fromisoformat(iso).timestamp() - quote["timestamp"] / 1e9


def outside_bar(prices, bar):
    """Prices beyond the saved minute bar's range. A real share of these means the units differ, and the docs are unclear on units."""
    return sum(1 for p in prices if p < bar["low"] - TICK or p > bar["high"] + TICK)


def summarise(trades, measured, scale_check=None):
    done = [m for m in measured if m["status"] == "MEASURED"]
    cancelled = [m for m in measured if m["status"] == ENTRY_CANCELLED]
    unmeasured = [m for m in measured if m["status"] == "UNMEASURED"]
    net = sum(m["net_usd"] for m in done)
    one_more = sum(m["net_usd"] - 2 * TICK * POINT * m["quantity"] for m in done)
    days = {t["session"]: 0.0 for t in trades}
    for m in done:
        days[m["session"]] += m["net_usd"]
    stops = [m["exit_slippage_ticks_past_stop"] for m in done if m.get("exit_slippage_ticks_past_stop") is not None]
    entries = [m["entry_cost_ticks_vs_model"] for m in done + cancelled]
    spreads = [m["entry_spread_ticks"] for m in done + cancelled]
    model_on_same = sum(m["net_model_usd"] for m in done)
    result = {"trades_saved": len(trades), "measured": len(done), "cancelled_at_measured_price": len(cancelled), "unmeasured": len(unmeasured), "unmeasured_reasons": dict(Counter(m.get("reason") for m in unmeasured)), "measured_net_usd": net, "measured_net_one_more_tick_per_side_usd": one_more, "model_net_1_tick_same_trades_usd": model_on_same,
              "model_net_1_tick_all_trades_usd": sum(t["net_pnl"] for t in trades), "median_entry_spread_ticks": statistics.median(spreads) if spreads else None, "entry_cost_ticks_vs_model": {"mean": statistics.mean(entries) if entries else None, "median": statistics.median(entries) if entries else None},
              "stop_slippage_ticks_past_stop": {"count": len(stops), "mean": statistics.mean(stops) if stops else None, "median": statistics.median(stops) if stops else None, "worst": max(stops) if stops else None}, "sequence_differs_from_model": sum("SEQUENCE_DIFFERS_FROM_MODEL" in m["flags"] for m in measured), "quote_size_below_order": sum("QUOTE_SIZE_BELOW_ORDER" in m["flags"] for m in measured), "stale_entry_quotes": sum("STALE_ENTRY_QUOTE" in m["flags"] for m in measured), "scale_check": scale_check,
              "max_drawdown_closed_usd": reports.max_drawdown([m["net_usd"] for m in done]), "mean_daily_net_ci_95_usd": reports.daily_net_interval(list(days.values())), "sign_flip_p_uncorrected": reports.sign_flip_p(list(days.values()))}
    scale_bad = scale_check is not None and scale_check["prices_checked"] and scale_check["outside_bar"] / scale_check["prices_checked"] > MAX_OUTSIDE_BAR_SHARE
    if len(done) + len(cancelled) < MIN_MEASURED or scale_bad:
        result["verdict"] = "INCONCLUSIVE"
    elif net <= 0:
        result["verdict"] = "DROP_RECOMMENDED"
    elif one_more <= 0:
        result["verdict"] = "FRAGILE"
    else:
        result["verdict"] = "SURVIVES_COST_CHECK"
    return result


class Cached:
    """Keeps each response as received and never asks twice, so a run can resume."""

    def __init__(self, provider):
        self.provider = provider

    def get(self, path, params):
        key = hashlib.sha256(json.dumps([path, params], sort_keys=True).encode()).hexdigest()[:32]
        file = RAW / f"{key}.json.gz"
        if file.exists():
            return json.loads(gzip.decompress(file.read_bytes()))
        payload = self.provider.get(pilot.BASE_URL + path, params)
        RAW.mkdir(parents=True, exist_ok=True)
        file.write_bytes(gzip.compress(json.dumps({k: v for k, v in payload.items() if k != "next_url"}).encode()))
        if payload.get("next_url"):
            raise RuntimeError("A single minute returned more than one page. Raise the limit before trusting this run.")
        return payload


def quote_at_time(cached, contract, stamp):
    """The quote standing at this time. `stamp` is an ISO time or exchange nanoseconds."""
    params = {"timestamp.lte": stamp if isinstance(stamp, int) else utc_iso(stamp), "sort": "timestamp.desc", "limit": 1}
    rows = cached.get(f"/futures/v1/quotes/{contract}", params).get("results") or []
    return rows[0] if rows else None


def minute_trades(cached, contract, exit_time):
    start = datetime.fromisoformat(exit_time).astimezone(timezone.utc)
    params = {"timestamp.gte": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "timestamp.lt": (start + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "sort": "timestamp.asc", "limit": 50000}
    return cached.get(f"/futures/v1/trades/{contract}", params).get("results") or []


def saved_minute_bars():
    """The admitted snapshot's bars, for checking price units. Keyed by the bar's New York start time."""
    import pandas as pd
    info = w.read(ROOT / "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json")["MNQ"]
    if w.sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("⚠️ MNQ snapshot hash mismatch")
    frame = pd.read_pickle(ROOT / info["snapshot"])
    return {t.isoformat(): {"high": h, "low": l} for t, h, l in zip(frame.bar_start_et, frame.high, frame.low)}


def plan():
    trades = load_saved()
    return {"version": "c1_cost_measurement_v1", "config_id": CONFIG_ID, "trades": len(trades), "sessions": len({t["session"] for t in trades}), "first": trades[0]["session"], "last": trades[-1]["session"], "contracts": sorted({t["contract"] for t in trades}), "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "source_ledger_sha256": w.sha(RESULTS / "trades.csv"), "code_sha256": w.sha(__file__),
            "plan_sha256": pilot.digest({"config": CONFIG_ID, "ledger": w.sha(RESULTS / "trades.csv"), "rule": DECISION_RULE, "min": MIN_MEASURED}), "requests_estimate": 3 * len(trades), "partition": "reused_development_20250317_20260102", "routing": {"native": "None.", "external": "Massive futures quotes and trades, only at saved trade times.", "unsupported": "Queue position, latency, real fills, independent validation."}, "broker_execution_enabled": False}


def check():
    """One request. Reports whether the plan is active, and prints no market data."""
    trade = load_saved()[0]
    provider = pilot.Provider()
    try:
        rows = provider.get(f"{pilot.BASE_URL}/futures/v1/quotes/{trade['contract']}", {"timestamp.lte": utc_iso(trade["entry_time"]), "sort": "timestamp.desc", "limit": 1}).get("results") or []
    except RuntimeError as exc:
        if "403" in str(exc):
            print("⏳ NOT_ENTITLED: the key cannot read futures quotes yet. Nothing was registered.")
            return 3
        raise
    print(f"✅ ENTITLED: {trade['contract']} quote {'found' if rows else 'empty'} at {trade['entry_time']}.")
    return 0 if rows else 4


def run():
    p = plan()
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if p["plan_sha256"] in known or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Already registered. A completed plan is not repeated.")
    if check() != 0:
        return 3
    w.write(OUT / "registration.json", p)
    registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=CONFIG_ID, spec_sha256=w.sha(ROOT / "reports/futures/trade_first/v1/STRATEGY_SPECIFICATIONS.md"), parameters={"plan_sha256": p["plan_sha256"], "decision_rule": DECISION_RULE, "rules": "Saved MNQ-C1 trades, fills from quotes"},
                                 instrument="MNQ", timeframe="Saved 5m signals, measured fills", partition=p["partition"], status="REGISTERED_COST_MEASUREMENT", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print("✅ Registered before reading any quote or trade for outcomes", flush=True)
    pilot.REQUEST_SPACING_SECONDS = SPACING_SECONDS
    cached = Cached(pilot.Provider())
    trades = load_saved()
    bars = saved_minute_bars()
    measured = []
    checked = outside = 0
    for i, trade in enumerate(trades):
        contract = trade["contract"]
        entry_quote = quote_at_time(cached, contract, trade["entry_time"])
        in_minute = [] if trade["exit_reason"].startswith("FORCED_FLAT") else minute_trades(cached, contract, trade["exit_time"])
        prices = [t["price"] for t in in_minute]
        checked += len(prices)
        outside += outside_bar(prices, bars[trade["exit_time"]]) if prices else 0
        row = {"signal_time": trade["signal_time"], "exit_reason_model": trade["exit_reason"], **measure_trade(trade, entry_quote, in_minute, lambda stamp: quote_at_time(cached, contract, stamp))}
        if entry_quote is not None and quote_age_seconds(entry_quote, trade["entry_time"]) > STALE_QUOTE_SECONDS:
            row["flags"] = row["flags"] + ["STALE_ENTRY_QUOTE"]
        measured.append(row)
        if (i + 1) % 20 == 0:
            print(f"… {i + 1} of {len(trades)}", flush=True)
    summary = summarise(trades, measured, {"prices_checked": checked, "outside_bar": outside})
    w.write(OUT / "trades_measured.json", measured)
    w.write(OUT / "results.json", {**summary, "plan_sha256": p["plan_sha256"], "decision_rule": DECISION_RULE, "requests": cached.provider.requests, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "QUOTE-BASED COSTS, NOT REAL FILLS"], "limits": ["Saved signals, sizes, stops and targets are kept, so the account path is not rerun when a trade is cancelled.", "Quote at the trigger moment. Queue position, latency and partial fills are unknown.", "Trades and quotes are the top of book only."]})
    registry.record_experiment_outcome(strategy_id=CONFIG_ID, plan_sha256=p["plan_sha256"], status="COST_MEASUREMENT_RESULT", outcome={k: summary[k] for k in ("measured", "cancelled_at_measured_price", "unmeasured", "measured_net_usd", "measured_net_one_more_tick_per_side_usd", "verdict")}, source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print("✅", {k: summary[k] for k in ("verdict", "measured", "cancelled_at_measured_price", "unmeasured", "measured_net_usd", "measured_net_one_more_tick_per_side_usd", "model_net_1_tick_same_trades_usd", "median_entry_spread_ticks", "stop_slippage_ticks_past_stop", "sequence_differs_from_model")})
    return 0


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.plan:
        p = plan()
        print(f"🎯 {p['trades']} trades, {p['sessions']} sessions, {p['first']} to {p['last']}, {p['contracts']}. About {p['requests_estimate']} requests. Nothing registered.")
        return 0
    return check() if args.check else run()


if __name__ == "__main__":
    raise SystemExit(main())
