#!/usr/bin/env python3
"""Bounded improvement cycle: three registered changes against the sealed v2 baseline.

M1 rests the entry limit for one entry bar, as the specification says, so stress
costs stop cancelling fills. M2 swaps the fixed 2R target for the engine's existing
trail. M3 gates on volatility regime, and is tested only on M2K, because the pattern
came from MNQ and MES trades and testing it there would be circular.

Frozen engine and signal files are not edited. The protocol and registry rows are
written before any modified result exists, and a repeat is refused. Admitted
development data only. No TradingView, provider or broker access.

    .venv/bin/python scripts/run_htf_modifications.py --plan
    .venv/bin/python scripts/run_htf_modifications.py
    .venv/bin/python scripts/run_htf_modifications.py --verify
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import diagnose_htf_study as diagnose  # noqa: E402
import run_htf_market_study as study  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_signals  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research.advanced_price_action.stage1_analysis import resample_rth  # noqa: E402
from src.research.candidate_intelligence import evaluate  # noqa: E402

FOLDER = ROOT / "reports/futures/claude_research/modifications_v1"
VERSION = "m1"
PARTITION = study.PARTITION
LAST_DEVELOPMENT_SESSION = "2026-01-02"
PRODUCTS = {"MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}, "MES": {"tick": .25, "point": 5., "fee": 1.22, "max_qty": 10},
            "M2K": {"tick": .10, "point": 5., "fee": 1.22, "max_qty": 10}}
PROTOCOL = {
    "M1_RESTING_LIMIT": {
        "markets": ["MNQ", "MES"],
        "change": "The limit at signal close plus one tick rests for one entry bar. A marketable open fills as before. Otherwise it fills at the limit on the first minute that trades one tick through it.",
        "evidence": "IOC filled 67% of MNQ and 82% of MES signals at 1 tick. At 3 ticks it filled 17% of MNQ and 0 of 120 MES signals, so the stress never tested MES. IOC also skipped a -$242.88 native loser on 2025-10-09.",
        "expected_effect": "Economics may fall. The purpose is to match the specification and make stress costs measurable.",
        "adoption": "Adopt if it moves local trades closer to the specification and to saved native entries, whatever the P&L does.",
    },
    "M2_TRAIL_EXIT": {
        "markets": ["MNQ", "MES"],
        "change": "Same entries as baseline. No fixed target. After +1R, trail two 5-minute ATR(14) behind the favorable extreme, using the engine's existing TRAIL rule from library config B3. Flat at 15:45.",
        "evidence": "Reclaim presets stop after reaching +1R in 2 of 7 to 4 of 12 trades, with median session MFE of 1.9R to 3.3R. Pullback presets time out often with median session MFE near 1R. Library B3 against B1 is mixed: MES +$2,329 vs -$20, MNQ -$1,670 vs -$390.",
        "expected_effect": "Keeps more of the larger moves, at the cost of giving back some 2R winners. Direction by market is not assumed.",
        "adoption": "Supported only under the decision rule below.",
    },
    "M3_VOLATILITY_GATE": {
        "markets": ["M2K"],
        "change": "Take a signal only if 15-minute ATR(14) at the signal is at least its rolling 20-session median. The threshold of 1.0 is fixed and not tuned.",
        "evidence": "On MNQ and MES 2R presets, above-median trades beat below-median trades in 9 of 10 traded family and timeframe pairs. Those trades suggested the gate, so they cannot test it.",
        "expected_effect": "Better selection on a market that did not suggest it. M2K dates overlap the source window, so this is cross-market, not independent validation.",
        "adoption": "Supported only under the decision rule below, on M2K.",
    },
}
DECISION_RULE = ("Each modified preset is compared with its baseline on paired daily P&L over all sessions, with a sign-flip test and Holm "
                 "correction across all 30 comparisons. SUPPORTED needs Holm p below 0.05, a positive difference, at least 30 trades and positive "
                 "net at base and with 2 extra ticks per side on the same fills. PROMISING needs a positive difference on both markets for the same "
                 "family and timeframe, but no significance. Otherwise NOT_SUPPORTED. Nothing is promoted, and no threshold is changed after results.")


def signal_times(config):
    return f"TF-CLAUDE-HTF-{config['market']}-{config['family']}-{config['tf']}-{config['modification']}-{VERSION}"


def planned_presets():
    rows = []
    for modification, spec in PROTOCOL.items():
        for market in spec["markets"]:
            for family in w.FAMILIES:
                for tf in (5, 15):
                    rows.append({"market": market, "family": family, "tf": tf, "modification": modification, "exit": "TRAIL" if modification.startswith("M2") else "2R",
                                 "reward_risk": 2, "htf": True})
    for family in w.FAMILIES:
        for tf in (5, 15):
            rows.append({"market": "M2K", "family": family, "tf": tf, "modification": "BASELINE", "exit": "2R", "reward_risk": 2, "htf": True})
    for row in rows:
        row["id"] = signal_times(row)
    return rows


def build_plan():
    sources = {str(Path(p).relative_to(ROOT)): w.sha(p) for p in (__file__, research_signals.__file__, w.__file__, execution.__file__, diagnose.__file__)}
    bindings = {market: diagnose.load_market_binding(market) for market in PRODUCTS}
    diagnostics = {name: w.sha(diagnose.OUT / name) for name in ("preset_diagnostics.json", "fill_mechanics.json")}
    presets = [{"config": c, "plan_sha256": study.digest({"config": c, "data": bindings[c["market"]]["sha256"], "sources": sources})} for c in planned_presets()]
    return {"protocol": PROTOCOL, "decision_rule": DECISION_RULE, "partition": PARTITION, "presets": presets, "sources": sources, "diagnostics_seen_before_registration": diagnostics,
            "data": {m: {k: bindings[m][k] for k in ("snapshot", "sha256")} for m in PRODUCTS}, "disclosure": "Hypotheses came from the v2 trades on these same dates. All results are exploratory. M2K baseline and M3 are new local trials on already-studied M2K dates.",
            "routing": {"native": "None run. Claude's TradingView grant is view-only. Saved native exports from 2026-10-28 are compared and labeled as such.",
                        "external": "Admitted licensed development snapshots only.", "unsupported": "Tick-level queue position, native parity, independent validation, actual Topstep survival."},
            "broker_execution_enabled": False, "api_spend_usd": 0}


def register(plan):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {p["plan_sha256"] for p in plan["presets"]} & known:
        raise SystemExit("⚠️ These presets are already registered. Nothing was run.")
    if FOLDER.exists():
        raise SystemExit(f"⚠️ {FOLDER} already exists. Use a new version rather than overwriting evidence.")
    w.write(FOLDER / "PROTOCOL.json", plan)
    (FOLDER / "PROTOCOL.sha256").write_text(w.sha(FOLDER / "PROTOCOL.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for preset in plan["presets"]:
        config = preset["config"]
        spec = PROTOCOL.get(config["modification"])
        registry.register_experiment(
            hypothesis=spec["expected_effect"] if spec else "M2K baseline for the M3 comparison.", strategy_id=config["id"], spec_sha256=w.sha(FOLDER / "PROTOCOL.json"),
            parameters={"plan_sha256": preset["plan_sha256"], "config": config, "decision_rule": DECISION_RULE},
            instrument=config["market"], timeframe=f"{config['tf']}m entry, 15m structure, 1h trend", partition=PARTITION,
            status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(FOLDER.relative_to(ROOT)))


def scaled_signals(config, minute, frame, info, tick):
    """research_signals assumes a 0.25 tick. Rescale prices so a tick maps to 0.25, then back."""
    if tick == .25:
        return research_signals.signals(config, minute, frame, info)
    scale = .25 / tick
    prices = ["open", "high", "low", "close", "ema20", "support", "resistance"]
    view = frame.copy()
    view[prices] = view[prices] * scale
    opening = minute.copy()
    opening[["high", "low"]] = opening[["high", "low"]] * scale
    rows = research_signals.signals(config, opening, view, info)
    for row in rows:
        for key in ("signal_close", "stop", "limit"):
            row[key] = round(round(row[key] / scale / tick) * tick, 10)
    return rows


def resting_fill(signal, minutes, tf, tick):
    """First minute a resting limit fills in the next entry bar, or None if it never does."""
    d, limit, start = signal["direction"], signal["limit"], pd.Timestamp(signal["signal_time"])
    window = minutes[(minutes.bar_start_et >= start) & (minutes.bar_start_et < start + pd.Timedelta(minutes=tf))]
    for row in window.itertuples():
        marketable = d * (row.open - limit) <= 1e-9
        traded_through = (row.low <= limit - tick + 1e-9) if d == 1 else (row.high >= limit + tick - 1e-9)
        if marketable or traded_through:
            return row.bar_start_et
    return None


@contextlib.contextmanager
def resting_engine(tick):
    """The frozen engine prices entry from the minute's open, so set that open for a resting fill."""
    original = execution.execute

    def execute(product, config, signal, minutes, qty, slip, account_pnl, floor, daily_floor):
        when, d, limit = pd.Timestamp(signal["signal_time"]), signal["direction"], signal["limit"]
        row = minutes.index[minutes.bar_start_et == when]
        if len(row):
            opening = float(minutes.at[row[0], "open"])
            if d * (opening + d * tick * slip - limit) > 1e-9:
                minutes = minutes.copy()
                minutes.loc[row[0], "open"] = limit - d * tick * slip
        return original(product, config, signal, minutes, qty, slip, account_pnl, floor, daily_floor)

    execution.execute = execute
    try:
        yield
    finally:
        execution.execute = original


def atr_five(minute):
    """The library's 5-minute ATR(14), per contract and known at each bar's close."""
    five = resample_rth(minute, 5).sort_values("bar_end_utc").reset_index(drop=True)
    prior = five.groupby("selected_contract").close.shift()
    true_range = pd.concat([five.high - five.low, (five.high - prior).abs(), (five.low - prior).abs()], axis=1).max(axis=1)
    five["atr5"] = true_range.groupby(five.selected_contract).transform(lambda x: x.rolling(14, min_periods=14).mean())
    return five[["bar_end_et", "atr5"]]


def gate_ratio(minute):
    bars = diagnose.context(minute)
    return bars[["bar_end_et", "atr_regime"]]


def known_value(table, column, when):
    row = table[table.bar_end_et <= when]
    return float(row.iloc[-1][column]) if len(row) else float("nan")


def prepare_signals(config, rows, minute_by_session, tables, tick):
    """Apply a modification to raw signals. Returns signals to run, plus those dropped."""
    prepared, dropped = [], []
    for raw in rows:
        signal, when = dict(raw), pd.Timestamp(raw["signal_time"])
        if config["modification"].startswith("M1"):
            filled = resting_fill(signal, minute_by_session[signal["session"]], config["tf"], PRODUCTS[config["market"]]["tick"]) if signal["session"] in minute_by_session else None
            if filled is None:
                dropped.append({**signal, "disposition": "LIMIT_NOT_REACHED"})
                continue
            signal["signal_bar_end"] = signal["signal_time"]
            signal["signal_time"] = filled.isoformat()
        elif config["modification"].startswith("M2"):
            signal["atr"] = known_value(tables["atr5"], "atr5", when)
            if not np.isfinite(signal["atr"]):
                dropped.append({**signal, "disposition": "ATR_UNAVAILABLE"})
                continue
        elif config["modification"].startswith("M3"):
            ratio = known_value(tables["gate"], "atr_regime", when)
            signal["vol_ratio"] = ratio
            if not np.isfinite(ratio) or ratio < 1.0:
                dropped.append({**signal, "disposition": "VOLATILITY_GATE"})
                continue
        prepared.append(signal)
    return prepared, dropped


def run_scenarios(config, signals, minute, info):
    market, tick = config["market"], PRODUCTS[config["market"]]["tick"]
    engine = resting_engine(tick) if config["modification"].startswith("M1") else contextlib.nullcontext()
    runs = {}
    with engine:
        for slip in (1, 3):
            trades, decisions, sessions, equity, account = execution.run_config(market, config, minute, signals, info, slip)
            for trade in trades:
                bar_end = next((s.get("signal_bar_end") for s in signals if s["signal_time"] == trade["signal_time"]), None)
                if bar_end:
                    trade["signal_bar_end"] = bar_end
            metrics = execution.metrics(trades, sessions, equity, account)
            runs[slip] = {"trades": trades, "decisions": decisions, "sessions": sessions, "equity_ranges": equity, "metrics": metrics,
                          "account_status": account.status, "account_risk": replay_account_risk(equity, sessions, metrics)}
    return runs


def net_at_extra_ticks(trades, market):
    meta = PRODUCTS[market]
    return {str(extra): round(sum(t["net_pnl"] - extra * 2 * meta["tick"] * meta["point"] * t["quantity"] for t in trades), 2) for extra in (0, 1, 2, 3)}


def card_for(config, runs, dropped):
    base, stress = runs[1], runs[3]
    months = {s["session"][:7]: 0.0 for s in base["sessions"]}
    for trade in base["trades"]:
        months[trade["session"][:7]] += trade["net_pnl"]
    review = evaluate({"trades": base["trades"], "net_profit": base["metrics"]["net_profit"], "metrics": base["metrics"], "monthly_net": months,
                       "funded_status": "MODELED_" + base["account_status"]}, stress["metrics"]["net_profit"])
    nets = sorted((t["net_pnl"] for t in base["trades"]), reverse=True)
    return {"id": config["id"], "config": config, "disposition": review["disposition"], "promotion_allowed": False, "review": review, "trades": len(nets),
            "net_base_usd": base["metrics"]["net_profit"], "net_3_tick_usd": stress["metrics"]["net_profit"], "trades_3_tick": len(stress["trades"]),
            "net_same_fills_by_extra_ticks_per_side": net_at_extra_ticks(base["trades"], config["market"]), "fees_usd": base["metrics"]["fees"],
            "profit_factor": base["metrics"]["profit_factor"], "closed_trade_drawdown_usd": base["metrics"]["closed_trade_max_drawdown"],
            "intrabar_drawdown_bound_usd": base["metrics"]["intrabar_max_drawdown_upper_bound"], "net_without_best_trade": round(sum(nets) - nets[0], 2) if nets else 0.,
            "signals_dropped": dict(Counter(d["disposition"] for d in dropped)), "signal_dispositions": dict(Counter(str(d["disposition"]) for d in base["decisions"])),
            "exit_reasons": dict(Counter(t["exit_reason"] for t in base["trades"])), "monthly_net_usd": months,
            "account_risk": {"base": base["account_risk"], "stress": stress["account_risk"], "note": "Frozen research thresholds on minute bars, not current Topstep rules or actual survival."}}


def paired(baseline_sessions, modified_sessions):
    before = {s["session"]: s["net_pnl"] for s in baseline_sessions}
    days = sorted(before)
    delta = np.array([next(s["net_pnl"] for s in modified_sessions if s["session"] == d) - before[d] for d in days])
    active = delta[np.abs(delta) > 1e-9]
    rng = np.random.default_rng(20261102)
    if len(active):
        flips = rng.choice([-1, 1], size=(20000, len(active)))
        p = float((np.abs((flips * active).sum(axis=1)) >= abs(active.sum()) - 1e-9).mean())
        draws = rng.choice(delta, size=(4000, len(delta)), replace=True).sum(axis=1)
        interval = [round(float(np.quantile(draws, .025)), 2), round(float(np.quantile(draws, .975)), 2)]
    else:
        p, interval = 1.0, [0., 0.]
    return {"total_difference_usd": round(float(delta.sum()), 2), "days_changed": len(active), "sign_flip_p": round(p, 4), "bootstrap_95_total": interval}


def attribute(baseline_trades, modified_trades):
    """Split the P&L change into trades added or removed, exits on shared entries, and costs."""
    key = lambda t: (t["session"], t.get("signal_bar_end") or t["signal_time"])
    before, after = {key(t): t for t in baseline_trades}, {key(t): t for t in modified_trades}
    shared = set(before) & set(after)
    return {"shared_trades": len(shared), "added_trades": len(set(after) - shared), "removed_trades": len(set(before) - shared),
            "net_of_added_usd": round(sum(after[k]["net_pnl"] for k in set(after) - shared), 2), "net_of_removed_usd": round(sum(before[k]["net_pnl"] for k in set(before) - shared), 2),
            "exit_change_on_shared_usd": round(sum(after[k]["net_pnl"] - before[k]["net_pnl"] for k in shared), 2),
            "fees_change_usd": round(sum(t["fees"] for t in modified_trades) - sum(t["fees"] for t in baseline_trades), 2)}


def holm(pvalues):
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adjusted, running = [0.] * len(pvalues), 0.
    for rank, index in enumerate(order):
        running = max(running, min(1., (len(pvalues) - rank) * pvalues[index]))
        adjusted[index] = round(running, 4)
    return adjusted


def baseline_run(config):
    run = study.study_folder(config["market"]) / "runs" / f"TF-CLAUDE-HTF-{config['market']}-{config['family']}-{config['tf']}-2R-v2"
    return w.read(run / "base.json")


def native_overlap(config, trades):
    """Saved 2026-10-28 TradingView entries against a local trade set. Not a fresh native run."""
    native, _ = study.native_entries({"family": config["family"], "tf": config["tf"], "exit": "2R"})
    labels = {t["entry"][:16] for t in native}
    local = {(t.get("signal_bar_end") or t["signal_time"])[:16] for t in trades}
    return {"native_entries": len(labels), "local_trades": len(local), "matched": len(labels & local), "native_only": sorted(labels - local), "local_only": sorted(local - labels)}


def compare(cards, runs_by_id):
    rows = []
    for card in cards:
        config = card["config"]
        if config["modification"] == "BASELINE":
            continue
        base = runs_by_id[f"TF-CLAUDE-HTF-M2K-{config['family']}-{config['tf']}-BASELINE-{VERSION}"][1] if config["market"] == "M2K" else baseline_run(config)
        mod = runs_by_id[config["id"]][1]
        row = {"id": config["id"], "modification": config["modification"], "market": config["market"], "family": config["family"], "tf": config["tf"],
               "baseline_trades": len(base["trades"]), "baseline_net_usd": round(sum(t["net_pnl"] for t in base["trades"]), 2), "modified_trades": card["trades"], "modified_net_usd": round(card["net_base_usd"], 2),
               "modified_net_2_extra_ticks_usd": card["net_same_fills_by_extra_ticks_per_side"]["2"], "modified_net_3_tick_usd": round(card["net_3_tick_usd"], 2), "modified_3_tick_trades": card["trades_3_tick"],
               "baseline_net_2_extra_ticks_usd": net_at_extra_ticks(base["trades"], config["market"])["2"], "account": card["account_risk"]["base"]["status"],
               **paired(base["sessions"], runs_by_id[config["id"]][1]["sessions"]), "attribution": attribute(base["trades"], mod["trades"])}
        if config["market"] == "MNQ":
            row["native_before"] = native_overlap(config, base["trades"])
            row["native_after"] = native_overlap(config, mod["trades"])
        rows.append(row)
    for row, adjusted in zip(rows, holm([r["sign_flip_p"] for r in rows])):
        row["holm_p"] = adjusted
    for row in rows:
        twin = [r for r in rows if r["modification"] == row["modification"] and r["family"] == row["family"] and r["tf"] == row["tf"] and r["market"] != row["market"]]
        if row["holm_p"] < .05 and row["total_difference_usd"] > 0 and row["modified_trades"] >= 30 and row["modified_net_usd"] > 0 and row["modified_net_2_extra_ticks_usd"] > 0:
            row["verdict"] = "SUPPORTED"
        elif twin and row["total_difference_usd"] > 0 and all(t["total_difference_usd"] > 0 for t in twin):
            row["verdict"] = "PROMISING"
        else:
            row["verdict"] = "NOT_SUPPORTED"
    return rows


def write_report(rows):
    money = lambda v: f"{'-' if v < 0 else ''}${abs(v):,.2f}"
    lines = ["# Improvement cycle: three registered modifications", "",
             "Simulated results on already-studied development dates, 2025-04-14 to 2026-01-02. Exploratory only. No native TradingView run took place.", "",
             f"**Decision rule, fixed before results.** {DECISION_RULE}", ""]
    for modification, spec in PROTOCOL.items():
        lines += [f"## {modification}", "", f"**Change.** {spec['change']}", "", f"**Evidence.** {spec['evidence']}", "", f"**Adoption.** {spec['adoption']}", "",
                  "| Market | Preset | Baseline: trades, net | Modified: trades, net | +2 ticks, same fills | 3 ticks (fills) | Difference | 95% interval | Holm p | Verdict |",
                  "|---|---|---:|---:|---:|---:|---:|---|---:|---|"]
        for row in [r for r in rows if r["modification"] == modification]:
            stressed = money(row["modified_net_3_tick_usd"]) if row["modified_3_tick_trades"] else "untested"
            lines.append(f"| {row['market']} | {row['family']} {row['tf']}m | {row['baseline_trades']}, {money(row['baseline_net_usd'])} | {row['modified_trades']}, {money(row['modified_net_usd'])} | "
                         f"{money(row['modified_net_2_extra_ticks_usd'])} | {stressed} ({row['modified_3_tick_trades']}) | {money(row['total_difference_usd'])} | {money(row['bootstrap_95_total'][0])} to {money(row['bootstrap_95_total'][1])} | {row['holm_p']} | {row['verdict']} |")
        lines.append("")
    lines += [f"**{sum(r['verdict'] == 'SUPPORTED' for r in rows)} of {len(rows)} comparisons met SUPPORTED.**", ""]
    (FOLDER / "REPORT.md").write_text("\n".join(lines))


def run(plan):
    register(plan)
    print(f"✅ Registered {len(plan['presets'])} presets before any modified result: {FOLDER.relative_to(ROOT)}")
    cards, runs_by_id, now = [], {}, lambda: datetime.now(timezone.utc).isoformat()
    for market in PRODUCTS:
        info, minute = diagnose.load_market(market)
        if max(info["admitted_sessions"]) > LAST_DEVELOPMENT_SESSION:
            raise ValueError("Snapshot reaches beyond the development window")
        execution.PRODUCTS.update({market: PRODUCTS[market]})
        by_session = {str(k): g for k, g in minute.groupby("session_end_date")}
        frames = {tf: w.features(minute, tf) for tf in (5, 15)}
        tables = {"atr5": atr_five(minute), "gate": gate_ratio(minute)}
        for preset in [p for p in plan["presets"] if p["config"]["market"] == market]:
            config = preset["config"]
            raw = scaled_signals(config, minute, frames[config["tf"]], info, PRODUCTS[market]["tick"])
            signals, dropped = prepare_signals(config, raw, by_session, tables, PRODUCTS[market]["tick"])
            runs = run_scenarios(config, signals, minute, info)
            card = card_for(config, runs, dropped)
            target = FOLDER / "runs" / config["id"]
            w.write(target / "base.json", {**runs[1], "dropped_signals": dropped})
            w.write(target / "stress_3_tick.json", runs[3])
            w.write(target / "card.json", card)
            cards.append(card)
            runs_by_id[config["id"]] = runs
            registry.record_experiment_outcome(
                strategy_id=config["id"], plan_sha256=preset["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT",
                outcome={"card_sha256": w.sha(target / "card.json"), "net_profit": card["net_base_usd"], "stress_net": card["net_3_tick_usd"], "commission_usd": card["fees_usd"],
                         "trades": card["trades"], "disposition": card["disposition"]}, source=str(FOLDER.relative_to(ROOT)), recorded_at=now())
            print(f"📊 {config['id']}: {card['trades']} trades, net {card['net_base_usd']:.2f}, 3 ticks {card['net_3_tick_usd']:.2f} ({card['trades_3_tick']})")
    rows = compare(cards, runs_by_id)
    w.write(FOLDER / "results.json", {"comparisons": rows, "cards": cards, "completed_at": now(), "decision_rule": DECISION_RULE})
    write_report(rows)
    print(f"✅ Report: {(FOLDER / 'REPORT.md').relative_to(ROOT)}")


def check_trades(trades, bars, meta, slip, label, evaluated, roll_sessions, problems):
    """Every fill must sit on a real minute, and its P&L must follow from its prices."""
    for t in trades:
        name, d, qty = f"{label} {t['entry_time']}", t["direction"], t["quantity"]
        entry_bar, exit_bar = bars.loc[pd.Timestamp(t["entry_time"])], bars.loc[pd.Timestamp(t["exit_time"])]
        margin = meta["tick"] * (slip + 1)
        if not float(entry_bar.low) - margin <= t["entry"] <= float(entry_bar.high) + margin:
            problems.append(f"{name}: entry outside that minute's range")
        if not float(exit_bar.low) - margin <= t["exit"] <= float(exit_bar.high) + margin:
            problems.append(f"{name}: exit outside that minute's range")
        gross = d * (t["exit"] - t["entry"]) * meta["point"] * qty
        if abs(gross - t["gross_pnl"]) > .005 or abs(gross - meta["fee"] * qty - t["net_pnl"]) > .005:
            problems.append(f"{name}: P&L does not follow from fill prices")
        if t["initial_risk_usd"] > 250 + 1e-7:
            problems.append(f"{name}: opening risk above $250")
        if t["session"] not in evaluated or t["session"] in roll_sessions:
            problems.append(f"{name}: trade on an ineligible session")


def verify():
    """Rebuild every figure from saved trades and bars, and replay gates and fills."""
    problems = []
    plan = w.read(FOLDER / "PROTOCOL.json")
    if w.sha(FOLDER / "PROTOCOL.json") != (FOLDER / "PROTOCOL.sha256").read_text().strip():
        problems.append("protocol checksum mismatch")
    for name, digest in plan["sources"].items():
        if name != "scripts/run_htf_modifications.py" and name != "scripts/diagnose_htf_study.py" and w.sha(ROOT / name) != digest:
            problems.append(f"{name} changed since registration")
    events = registry.read_registry()
    checked = 0
    for market in PRODUCTS:
        info, minute = diagnose.load_market(market)
        meta = PRODUCTS[market]
        bars = minute.set_index("bar_start_et")
        by_session = {str(k): g for k, g in minute.groupby("session_end_date")}
        tables = {"gate": gate_ratio(minute)}
        evaluated = set(info["evaluation_sessions"])
        for preset in [p for p in plan["presets"] if p["config"]["market"] == market]:
            config = preset["config"]
            run = FOLDER / "runs" / config["id"]
            card, base, stress = w.read(run / "card.json"), w.read(run / "base.json"), w.read(run / "stress_3_tick.json")
            for scenario, slip in ((base, 1), (stress, 3)):
                check_trades(scenario["trades"], bars, meta, slip, config["id"], evaluated, info.get("roll_sessions", []), problems)
                checked += len(scenario["trades"])
            if abs(sum(t["net_pnl"] for t in base["trades"]) - card["net_base_usd"]) > .005 or abs(sum(t["net_pnl"] for t in stress["trades"]) - card["net_3_tick_usd"]) > .005:
                problems.append(f"{config['id']}: card net differs from trades")
            if replay_account_risk(base["equity_ranges"], base["sessions"], base["metrics"]) != card["account_risk"]["base"]:
                problems.append(f"{config['id']}: account risk differs on replay")
            if config["modification"].startswith("M3"):
                for decision in base["decisions"]:
                    when = pd.Timestamp(decision["signal_time"])
                    seen = minute[minute.bar_start_et < when]
                    if known_value(gate_ratio(seen.tail(390 * 45)), "atr_regime", when) < 1.0 and decision["disposition"] == "FILLED":
                        problems.append(f"{config['id']} {when}: gate does not hold on data cut at the signal")
            if config["modification"].startswith("M1"):
                for t in base["trades"]:
                    if t["entry_time"] != t["signal_time"]:
                        problems.append(f"{config['id']}: entry minute differs from fill minute")
                for decision in base["decisions"]:
                    start = pd.Timestamp(decision["signal_bar_end"])
                    fill = pd.Timestamp(decision["signal_time"])
                    if not start <= fill < start + pd.Timedelta(minutes=config["tf"]):
                        problems.append(f"{config['id']} {start}: fill outside the next entry bar")
            registered = [e for e in events if e["event_type"] == "experiment_registration" and e.get("parameters", {}).get("plan_sha256") == preset["plan_sha256"]]
            outcome = [e for e in events if e["event_type"] == "experiment_outcome" and e.get("plan_sha256") == preset["plan_sha256"]]
            if len(registered) != 1 or len(outcome) != 1:
                problems.append(f"{config['id']}: expected one registration and one outcome")
            elif registered[0]["recorded_at"] >= outcome[0]["recorded_at"] or outcome[0]["outcome"]["card_sha256"] != w.sha(run / "card.json"):
                problems.append(f"{config['id']}: registry order or card digest is wrong")
    report = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "trades_checked": checked, "presets": len(plan["presets"]), "registry_events": len(events), "broker_execution_enabled": False}
    w.write(FOLDER / "verification.json", report)
    sealed = {str(p.relative_to(FOLDER)): w.sha(p) for p in sorted(FOLDER.rglob("*")) if p.is_file() and p.name != "CHECKSUMS.json"}
    (FOLDER / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"{'✅' if not problems else '❌'} {report['verification']}: {report['presets']} presets, {checked} trades checked, {len(problems)} problems")
    for problem in problems[:20]:
        print(f"⚠️ {problem}")
    return 0 if not problems else 1


DECISIONS = {"M1_RESTING_LIMIT": "ADOPTED_AS_EXECUTION_CORRECTION", "M2_TRAIL_EXIT": "REJECTED", "M3_VOLATILITY_GATE": "REJECTED", "BASELINE": "COMPARATOR_ONLY"}
NEXT_QUESTION = ("Does MNQ-C1 hold on its registered independent evaluation (TF-MNQ-C1-INDEPENDENT-01)? This needs the owner's CME matching-hours request. "
                 "Do not tune this family further on the consumed window.")


def record_decisions():
    """Append one conclusion per preset. Refuses unverified or altered evidence."""
    if w.read(FOLDER / "verification.json")["verification"] != "PASSED":
        raise ValueError("Study verification did not pass; no conclusion recorded")
    sealed = json.loads((FOLDER / "CHECKSUMS.json").read_text())
    if any(w.sha(FOLDER / name) != digest for name, digest in sealed.items()):
        raise ValueError("Study files no longer match CHECKSUMS.json; no conclusion recorded")
    plan, events, added = w.read(FOLDER / "PROTOCOL.json"), registry.read_registry(), 0
    source_sha = w.sha(FOLDER / "results.json")
    recorded_at = datetime.now(timezone.utc).isoformat()
    for preset in plan["presets"]:
        config = preset["config"]
        outcome = next(e for e in events if e["event_type"] == "experiment_outcome" and e.get("plan_sha256") == preset["plan_sha256"])
        added += registry.append_event({
            "event_id": study.digest(["disposition", outcome["event_id"]]), "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"],
            "outcome_event_id": outcome["event_id"], "result_sha256": outcome["result_sha256"], "strategy_id": config["id"], "status": DECISIONS[config["modification"]],
            "next_question": NEXT_QUESTION, "source": str((FOLDER / "results.json").relative_to(ROOT)), "source_sha256": source_sha, "recorded_at": recorded_at, "broker_execution_enabled": False})
    print(f"✅ {added} disposition events added to the registry")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true", help="Print the plan and stop. Opens no price data.")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--record", action="store_true", help="Record the fixed decisions in the registry after verification.")
    args = parser.parse_args()
    if args.verify:
        return verify()
    if args.record:
        return record_decisions()
    plan = build_plan()
    if args.plan:
        print(f"🎯 {len(plan['presets'])} presets: {dict(Counter(p['config']['modification'] for p in plan['presets']))}. Nothing registered.")
        return 0
    run(plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
