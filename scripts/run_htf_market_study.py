#!/usr/bin/env python3
"""Run the registered 1h/15m preset family on an admitted micro with corrected signals.

Version 2 uses src/backtest/research_signals.py, which restores the 10:00 15-minute
bar. Features and the trade-first engine are reused without editing either, so the
frozen result hashes stay valid. Registers every preset before any price data is
opened, refuses to repeat a plan, and never reads outside the admitted development
snapshot. No TradingView, provider or broker access.

    .venv/bin/python scripts/run_htf_market_study.py --market MES --plan
    .venv/bin/python scripts/run_htf_market_study.py --market MES
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_signals  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research.candidate_intelligence import evaluate  # noqa: E402

# M2K is absent on purpose: the signals hard-code a 0.25 tick and M2K trades in 0.10.
MARKETS = {"MES": {"tick": .25, "point": 5., "fee": 1.22, "max_qty": 10},
           "MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}}
BINDINGS = ROOT / "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json"
PARTITION = "reused_development_20250317_20260102"
VERSION = "v2"
HYPOTHESIS = ("With the omitted 10:00 15-minute bar restored, the registered higher-timeframe preset family "
              "has positive net after costs on MNQ and MES under otherwise identical rules.")
DECISION_RULE = ("INVESTIGATE_ONLY needs net > 0, at least 30 trades, a positive 3-tick result and at least "
                 "3 active months. Anything else is not pursued. No parameter is tuned on this result.")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def study_folder(market, version=VERSION):
    return ROOT / f"reports/futures/claude_research/{market.lower()}_htf_{version}"


def load_binding(market):
    """The same checks as w.binding(), for a market the workbench does not serve."""
    info = w.read(BINDINGS)[market]
    if info["backtest_permitted"] is not True or info["status"] != "ADMITTED_WITH_EXCLUSIONS":
        raise ValueError("Development data is not admitted")
    for key, expected in (("snapshot", "sha256"), ("admission", "admission_sha256")):
        if w.sha(ROOT / info[key]) != info[expected]:
            raise ValueError("Development evidence hash mismatch: " + key)
    return info


def presets(market):
    return [{"id": f"TF-CLAUDE-HTF-{market}-{family}-{tf}-{exit_}-{VERSION}", "family": family, "tf": tf,
             "exit": exit_, "reward_risk": int(exit_[0]), "htf": True}
            for tf in (5, 15) for family in w.FAMILIES for exit_ in ("2R", "3R")]


def build_plan(market, info):
    sources = {str(Path(p).relative_to(ROOT)): w.sha(p) for p in
               (w.__file__, research_signals.__file__, execution.__file__, __file__,
                ROOT / "src/research/advanced_price_action/stage1_analysis.py")}
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    rows = []
    for config in presets(market):
        plan = digest({"config": config, "market": market, "data": info["sha256"], "spec": spec,
                       "signals": sources["src/backtest/research_signals.py"],
                       "features": sources["src/backtest/research_workbench.py"],
                       "engine": sources["src/backtest/research_execution.py"]})
        rows.append({"config": config, "plan_sha256": plan})
    return {"market": market, "version": VERSION, "signal_version": research_signals.SIGNAL_VERSION, "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE,
            "product": MARKETS[market], "data": {k: info[k] for k in ("snapshot", "sha256", "status", "reuse")},
            "data_window": {"start": info["evaluation_sessions"][0], "end": info["evaluation_sessions"][-1],
                            "sessions": len(info["evaluation_sessions"]), "warmup": len(info["warmup_sessions"])},
            "spec_sha256": spec, "sources": sources, "presets": rows,
            "cost_scenarios": {"base": "1 adverse tick per side, $1.22 round turn",
                               "stress_engine": "3 adverse ticks; the entry limit cancels most fills",
                               "stress_same_fills": "Base fills less 2 more ticks per side on every trade. Overstates target exits."},
            "routing": {"native": "None run. Claude's TradingView grant is read-only.",
                        "external": f"Admitted licensed {market} development snapshot only.",
                        "unsupported": "Native parity, tick-level fills, independent validation, actual Topstep survival."},
            "broker_execution_enabled": False, "api_spend_usd": 0}


def register(plan):
    """Write the plan and registry rows first. A plan registered twice is refused."""
    folder = study_folder(plan["market"])
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry()
             if r["event_type"] == "experiment_registration"}
    wanted = {p["plan_sha256"] for p in plan["presets"]}
    if wanted & known:
        raise SystemExit(f"⚠️ {len(wanted & known)} presets are already registered. Nothing was run. See {folder}")
    if folder.exists():
        raise SystemExit(f"⚠️ {folder} already exists. Use a new version rather than overwriting evidence.")
    w.write(folder / "registration.json", plan)
    (folder / "registration.sha256").write_text(w.sha(folder / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for preset in plan["presets"]:
        config = preset["config"]
        registry.register_experiment(
            hypothesis=HYPOTHESIS, strategy_id=config["id"], spec_sha256=plan["spec_sha256"],
            parameters={"plan_sha256": preset["plan_sha256"], "config": config, "decision_rule": DECISION_RULE},
            instrument=plan["market"], timeframe=f"{config['tf']}m entry, 15m structure, 1h trend", partition=PARTITION,
            status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(folder.relative_to(ROOT)))
    return folder


def session_ci(sessions):
    """Bootstrap 95% interval on mean daily net, fixed seed. Sessions are not independent of selection."""
    daily = np.array([s["net_pnl"] for s in sessions])
    if not daily.any():
        return None
    draws = np.random.default_rng(20261101).choice(daily, size=(4000, len(daily)), replace=True).mean(axis=1)
    return [round(float(np.quantile(draws, .025)), 2), round(float(np.quantile(draws, .975)), 2)]


def monthly(trades, sessions):
    months = {s["session"][:7]: 0.0 for s in sessions}
    for trade in trades:
        months[trade["session"][:7]] += trade["net_pnl"]
    return months


def run_one(market, config, minute, frame, info, folder, signal_fn=research_signals.signals):
    meta = MARKETS[market]
    signals = signal_fn(config, minute, frame, info)
    runs = {}
    for slip in (1, 3):
        trades, decisions, sessions, equity, account = execution.run_config(market, config, minute, signals, info, slip)
        runs[slip] = {"trades": trades, "decisions": decisions, "sessions": sessions, "equity_ranges": equity,
                      "metrics": execution.metrics(trades, sessions, equity, account), "account_status": account.status,
                      "account_risk": replay_account_risk(equity, sessions, execution.metrics(trades, sessions, equity, account))}
    base, stress = runs[1], runs[3]
    extra = 2 * 2 * meta["tick"] * meta["point"]
    same_fills = sum(t["net_pnl"] - extra * t["quantity"] for t in base["trades"])
    result = {"trades": base["trades"], "net_profit": base["metrics"]["net_profit"], "metrics": base["metrics"],
              "monthly_net": monthly(base["trades"], base["sessions"]), "funded_status": "MODELED_" + base["account_status"]}
    review = evaluate(result, stress["metrics"]["net_profit"])
    card = {"id": config["id"], "config": config, "disposition": review["disposition"], "promotion_allowed": False,
            "review": review, "trades": len(base["trades"]), "distinct_sessions": base["metrics"]["distinct_sessions"],
            "net_base_usd": base["metrics"]["net_profit"], "net_3_tick_usd": stress["metrics"]["net_profit"],
            "trades_3_tick": len(stress["trades"]), "net_same_fills_plus_2_ticks_usd": same_fills,
            "fees_usd": base["metrics"]["fees"], "profit_factor": base["metrics"]["profit_factor"],
            "closed_trade_drawdown_usd": base["metrics"]["closed_trade_max_drawdown"],
            "intrabar_drawdown_bound_usd": base["metrics"]["intrabar_max_drawdown_upper_bound"],
            "mean_daily_net_ci_95_usd": session_ci(base["sessions"]),
            "signals": len(signals), "signal_dispositions": dict(Counter(str(d["disposition"]) for d in base["decisions"])),
            "exit_reasons": dict(Counter(t["exit_reason"] for t in base["trades"])),
            "long_short_net_usd": {"long": sum(t["net_pnl"] for t in base["trades"] if t["direction"] == 1),
                                   "short": sum(t["net_pnl"] for t in base["trades"] if t["direction"] == -1)},
            "monthly_net_usd": result["monthly_net"],
            "account_risk": {"base": base["account_risk"], "stress": stress["account_risk"],
                             "note": "Frozen research thresholds on minute bars, not current Topstep rules or actual survival."}}
    target = folder / "runs" / config["id"]
    w.write(target / "base.json", base)
    w.write(target / "stress_3_tick.json", stress)
    w.write(target / "card.json", card)
    with (target / "trades.csv").open("w", newline="") as handle:
        columns = ["session", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop",
                   "target", "exit", "exit_reason", "quantity", "gross_pnl", "fees", "net_pnl", "net_r", "cumulative_net"]
        writer = csv.DictWriter(handle, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(base["trades"])
    return card, w.sha(target / "card.json")


def mnq_comparison():
    """Prior MNQ results for the same rules, from the verified Arca batch."""
    path = ROOT / "reports/futures/arca_v1/verification_329342b6.json"
    saved = w.read(path)
    return {"source": str(path.relative_to(ROOT)), "source_sha256": w.sha(path), "verification": saved["verification"],
            "presets": {p["preset"].replace("TF-LOCAL-HTF-", "").replace("-v2", ""):
                        {"trades": p["trades"], "net_base_usd": p["net_base_usd"], "net_3_tick_usd": p["net_stress_usd"]}
                        for p in saved["presets"]}}


def prior_results(market):
    """The same presets before the correction, keyed by family, timeframe and exit."""
    if market == "MNQ":
        return mnq_comparison()
    path = study_folder(market, "v1") / "results.json"
    return {"source": str(path.relative_to(ROOT)), "source_sha256": w.sha(path),
            "presets": {f"{c['config']['family']}-{c['config']['tf']}-{c['config']['exit']}":
                        {"trades": c["trades"], "net_base_usd": c["net_base_usd"], "net_3_tick_usd": c["net_3_tick_usd"]}
                        for c in w.read(path)["cards"]}}


def native_entries(config):
    """Saved MNQ TradingView entries at 1 tick. A fill's bar label equals the signal bar's end."""
    rows = w.read(w.NATIVE / "NATIVE_VERIFICATION.json")
    name = f"{config['family']}_{config['tf']}_{config['exit']}_1tick.xlsx"
    row = next(r for r in rows if r["file"] == name)
    return row["trades"], row["verified_net_usd"]


def write_report(market, folder, plan, cards, comparison):
    money = lambda v: f"{'-' if v < 0 else ''}${abs(v):,.2f}"
    lines = [f"# {market} higher-timeframe preset study {VERSION}", "",
             f"Simulated results on {plan['data_window']['start']} to {plan['data_window']['end']}, "
             f"{plan['data_window']['sessions']} sessions of already-studied development data. Not independent validation.", "",
             f"**Hypothesis.** {HYPOTHESIS}", "", f"**Decision rule, fixed before the run.** {DECISION_RULE}", "",
             "| Preset | Trades | Net, 1 tick | Fees | Same fills +2 ticks | Net, 3 ticks (fills) | Max DD bound | Account | Before fix: trades | Before fix: net | Disposition |",
             "|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---|"]
    for card in cards:
        config = card["config"]
        prior = comparison["presets"][f"{config['family']}-{config['tf']}-{config['exit']}"]
        lines.append(f"| {config['family']} {config['tf']}m {config['exit']} | {card['trades']} | {money(card['net_base_usd'])} | "
                     f"{money(card['fees_usd'])} | {money(card['net_same_fills_plus_2_ticks_usd'])} | "
                     f"{money(card['net_3_tick_usd']) if card['trades_3_tick'] else 'untested'} ({card['trades_3_tick']}) | {money(card['intrabar_drawdown_bound_usd'])} | "
                     f"{card['account_risk']['base']['status']} | {prior['trades']} | {money(prior['net_base_usd'])} | {card['disposition']} |")
    passed = [c["id"] for c in cards if c["disposition"] == "INVESTIGATE_ONLY"]
    lines += ["", f"**Result.** {len(passed)} of {len(cards)} presets met the decision rule. "
              f"{sum(c['net_base_usd'] > 0 for c in cards)} were positive at base cost and "
              f"{sum(c['net_base_usd'] > 0 and c['net_3_tick_usd'] > 0 for c in cards)} at both cost levels. "
              f"The most active preset made {max(c['trades'] for c in cards)} trades.", "",
              "## Limitations", "", "- Local replay uses next-minute minute-bar fills, not tick data or resting orders.",
              "- At 3 ticks the entry limit cancels most fills, so that column can improve by trading less. Zero fills are untested, and the decision rule still cannot pass them.",
              "- EMAs and pivots still cross contract changes, and the local fill model is unchanged. Only the 10:00 omission was corrected.",
              "- Account status uses frozen research thresholds, not current Topstep rules.",
              "- No native TradingView run. Parity is not established.",
              f"- Reused data: {plan['data']['reuse']}.", "",
              f"Reproduce the check with `.venv/bin/python scripts/verify_htf_market_study.py --market {market}`.", ""]
    (folder / "REPORT.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", required=True, choices=sorted(MARKETS))
    parser.add_argument("--plan", action="store_true", help="Print the plan and stop. Opens no price data.")
    args = parser.parse_args()
    market = args.market
    info = load_binding(market)
    plan = build_plan(market, info)
    if args.plan:
        print(f"🎯 {len(plan['presets'])} presets on {market}, {plan['data_window']['sessions']} sessions. Nothing registered.")
        return 0
    folder = register(plan)
    print(f"✅ Registered {len(plan['presets'])} presets before opening price data: {folder.relative_to(ROOT)}")
    execution.PRODUCTS.update({market: MARKETS[market]})
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if set(minute.session_end_date.astype(str)) != set(info["admitted_sessions"]):
        raise ValueError("Snapshot session allowlist mismatch")
    if minute.bar_start_utc.duplicated().any():
        raise ValueError("Duplicate minutes")
    frames = {tf: w.features(minute, tf) for tf in (5, 15)}
    cards, now = [], lambda: datetime.now(timezone.utc).isoformat()
    for preset in plan["presets"]:
        config = preset["config"]
        card, card_sha = run_one(market, config, minute, frames[config["tf"]], info, folder)
        cards.append(card)
        registry.record_experiment_outcome(
            strategy_id=config["id"], plan_sha256=preset["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT",
            outcome={"card_sha256": card_sha, "net_profit": card["net_base_usd"], "stress_net": card["net_3_tick_usd"],
                     "commission_usd": card["fees_usd"], "trades": card["trades"], "disposition": card["disposition"]},
            source=str(folder.relative_to(ROOT)), recorded_at=now())
        print(f"📊 {config['id']}: {card['trades']} trades, net {card['net_base_usd']:.2f}, 3 ticks {card['net_3_tick_usd']:.2f}, {card['disposition']}")
    comparison = prior_results(market)
    w.write(folder / "results.json", {"market": market, "cards": cards, "before_fix": comparison, "completed_at": now()})
    write_report(market, folder, plan, cards, comparison)
    print(f"✅ Report: {(folder / 'REPORT.md').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
