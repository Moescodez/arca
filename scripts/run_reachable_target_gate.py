#!/usr/bin/env python3
"""One registered modification: refuse a trade whose 2R target lies beyond a typical day's range.

Reason, measured on the 12 stock and ETF pilot presets: trades with stops wider than
60 bps lost $6,109 on 107 trades, and only 24 of 209 trades reached the target. A stop
wider than half the average daily range puts a 2R target beyond a whole typical day.
The threshold comes from that arithmetic and is not fitted.

MNQ and MES did not suggest this, so they are the test. The four pilot instruments
suggested it, so their rows are in-sample and cannot support it. Compared against an
unchanged baseline on the same engine. No TradingView or broker access. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_reachable_target_gate.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_reachable_target_gate.py
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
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

OUT = ROOT / "reports/futures/claude_research/reachable_target_gate_v1"
PARTITION = pilot.PARTITION
FRACTION_OF_RANGE = .5
LOOKBACK = 20
REFUSAL = "TARGET_BEYOND_TYPICAL_RANGE"
TEST_MARKETS = ("MNQ", "MES")
IN_SAMPLE = tuple(pilot.PRIMARY)
HYPOTHESIS = ("Refusing a trade whose 2R target exceeds the average daily range of the prior 20 sessions removes trades that seldom reach their target, "
              "and improves net on markets that did not suggest the idea.")
DECISION_RULE = ("SUPPORTED needs, on MNQ and MES only, Holm p below 0.05 on paired daily P&L across all 18 comparisons, a positive difference, at least 30 modified trades and "
                 "positive modified net. PROMISING needs a positive difference on both MNQ and MES in total. Stock and ETF rows suggested the idea, so they can only be DESCRIPTIVE. Otherwise NOT_SUPPORTED. No threshold is changed on this result.")


def average_ranges(frame):
    """Mean high-to-low range of the prior 20 sessions, for each session. Uses nothing from that session or later."""
    daily = frame.groupby("session_end_date", sort=True).agg(high=("high", "max"), low=("low", "min"))
    ranges = (daily.high - daily.low).shift(1).rolling(LOOKBACK).mean()
    return {day: float(value) for day, value in ranges.items() if not np.isnan(value)}


class ReachableTargetGate:
    """Refuses before sizing, and only when flat, so no other refusal changes."""
    average_range = {}

    def _decide(self, signal, m):
        typical = self.average_range.get(m.session)
        distance = signal["direction"] * (signal["limit"] - signal["stop"])
        flat = self.position is None and self.clock_utc >= self.available_utc
        if flat and typical is not None and distance > FRACTION_OF_RANGE * typical and m.session not in self.roll_sessions and self.account.status == "SURVIVED":
            decision = dict(signal)
            decision["trial_id"] = f"TF-GATE-{self.product}-{self.config['id']}"
            decision["disposition"] = REFUSAL
            decision["typical_range"] = typical
            self.decisions.append(decision)
            self._emit("SIGNAL", direction=signal["direction"], signal_time=signal["signal_time"], signal_close=signal["signal_close"], stop=signal["stop"], limit=signal["limit"], setup=signal["setup"], contract=signal["contract"])
            self._emit("DECISION", disposition=REFUSAL, signal_time=signal["signal_time"], stop_distance=distance, typical_range=typical)
            return
        super()._decide(signal, m)


def gated(cls, ranges, model):
    return type("Gated" + cls.__name__, (ReachableTargetGate, cls), {"average_range": ranges, "model": model})


def config_for(market, family, version):
    return {"id": f"TF-GATE-{market}-{family}-5-2R-{version}", "family": family, "tf": 5, "exit": "2R", "reward_risk": 2, "htf": True}


def plan():
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    rows = []
    for market in TEST_MARKETS + IN_SAMPLE:
        for family in pilot.FAMILIES:
            config = config_for(market, family, "reachable-target-v1")
            rows.append({"market": market, "role": "TEST" if market in TEST_MARKETS else "IN_SAMPLE", "config": config,
                         "plan_sha256": pilot.digest({"gate": FRACTION_OF_RANGE, "lookback": LOOKBACK, "config": config, "model": resting.RestingLimitV2Engine.model, "spec": spec})})
    return {"modification": "REACHABLE_TARGET_GATE_V1", "fraction_of_range": FRACTION_OF_RANGE, "lookback_sessions": LOOKBACK, "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "spec_sha256": spec,
            "execution_model": resting.RestingLimitV2Engine.model, "partition": PARTITION, "presets": rows, "code_sha256": {"gate": w.sha(__file__), "resting": w.sha(resting.__file__), "engine": w.sha(engine.__file__)}, "broker_execution_enabled": False}


def register(p):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known or OUT.exists():
        raise SystemExit(f"⚠️ Already registered or {OUT} exists. Nothing was repeated.")
    w.write(OUT / "registration.json", p)
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=row["config"]["id"], spec_sha256=p["spec_sha256"], parameters={"plan_sha256": row["plan_sha256"], "config": row["config"], "role": row["role"], "decision_rule": DECISION_RULE},
                                     instrument=row["market"], timeframe="5m entry, 15m structure, 1h trend", partition=PARTITION, status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))


def load(market):
    if market in TEST_MARKETS:
        info = study.load_binding(market)
        execution.PRODUCTS[market] = study.MARKETS[market]
        frame = pd.read_pickle(ROOT / info["snapshot"])
        if set(frame.session_end_date.astype(str)) != set(info["admitted_sessions"]):
            raise SystemExit("⚠️ Snapshot session allowlist mismatch")
        return frame, info, None
    admission = w.read(pilot.OUT / "admission.json")["admissions"][market]
    if w.sha(ROOT / admission["snapshot"]) != admission["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot hash changed: " + market)
    frame = pd.read_pickle(ROOT / admission["snapshot"])
    days = sorted(frame.session_end_date.unique())
    execution.PRODUCTS[market] = pilot.EQUITY_PRODUCT
    return frame, {"evaluation_sessions": days[pilot.WARMUP_SESSIONS:], "roll_sessions": []}, pilot.equity


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    p = plan()
    if args.plan:
        print(f"🎯 {len(p['presets'])} modified presets, nothing registered. {sum(x['role'] == 'TEST' for x in p['presets'])} test, {sum(x['role'] == 'IN_SAMPLE' for x in p['presets'])} in-sample.")
        return 0
    register(p)
    print(f"✅ Registered {len(p['presets'])} before computing any gated result")
    cards = []
    v2 = resting.RestingLimitV2Engine
    for market in TEST_MARKETS + IN_SAMPLE:
        frame, info, wrap = load(market)
        data = engine.MinuteData(frame)
        ranges = average_ranges(frame)
        for row in [r for r in p["presets"] if r["market"] == market]:
            config = row["config"]
            baseline_config = {**config, "id": config["id"].replace("reachable-target-v1", "baseline")}
            base_cls, gate_cls = (wrap or (lambda c: c))(v2), (wrap or (lambda c: c))(gated(v2, ranges, "replay_resting_limit_v2_reachable_target_v1"))
            base = base_cls(data, baseline_config, info, product=market).run()
            modified = gate_cls(data, config, info, product=market).run()
            base_days = np.array([s["net_pnl"] for s in base.sessions])
            mod_days = np.array([s["net_pnl"] for s in modified.sessions])
            refused = [d for d in modified.decisions if d["disposition"] == REFUSAL]
            stats = reports.trade_statistics(modified.trades, modified.sessions)
            base_stats = reports.trade_statistics(base.trades, base.sessions)
            removed_sessions = {t["session"] for t in base.trades} - {t["session"] for t in modified.trades}
            cards.append({"id": config["id"], "market": market, "family": config["family"], "role": row["role"], "signals": len(modified.decisions), "refused_by_gate": len(refused), "baseline": {k: base_stats[k] for k in ("trades", "net_usd", "profit_factor", "max_drawdown_closed_usd", "win_rate")},
                          "modified": {k: stats[k] for k in ("trades", "net_usd", "profit_factor", "max_drawdown_closed_usd", "win_rate", "net_without_best_trade_usd", "exit_reasons")}, "difference_usd": stats["net_usd"] - base_stats["net_usd"],
                          "paired_sign_flip_p": reports.sign_flip_p(mod_days - base_days), "paired_interval_95_usd_per_day": reports.daily_net_interval(mod_days - base_days), "baseline_net_on_sessions_no_longer_traded_usd": float(sum(t["net_pnl"] for t in base.trades if t["session"] in removed_sessions)),
                          "modified_same_fill": reports.same_fill_cost(modified.trades, 2, execution.PRODUCTS[market]["tick"], execution.PRODUCTS[market]["point"]) if market in TEST_MARKETS else reports.same_fill_bps(modified.trades, 5, 1.), "account_status": modified.account.status, "evidence_chain": modified.chain, "plan_sha256": row["plan_sha256"]})
            w.write(OUT / "runs" / config["id"] / "modified.json", modified.result())
            w.write(OUT / "runs" / config["id"] / "baseline.json", base.result())
            card = cards[-1]
            print(f"📊 {market} {config['family']}: refused {card['refused_by_gate']} of {card['signals']}. Baseline {card['baseline']['trades']}, {card['baseline']['net_usd']:.2f}. Modified {card['modified']['trades']}, {card['modified']['net_usd']:.2f}. Difference {card['difference_usd']:.2f}, p {card['paired_sign_flip_p']}", flush=True)
    for card, adjusted in zip(cards, pilot.holm([c["paired_sign_flip_p"] for c in cards])):
        card["holm_p"] = adjusted
    test = [c for c in cards if c["role"] == "TEST"]
    promising = all(sum(c["difference_usd"] for c in test if c["market"] == market) > 0 for market in TEST_MARKETS)
    for card in cards:
        if card["role"] != "TEST":
            card["verdict"] = "DESCRIPTIVE_IN_SAMPLE"
        elif card["holm_p"] is not None and card["holm_p"] < .05 and card["difference_usd"] > 0 and card["modified"]["trades"] >= 30 and card["modified"]["net_usd"] > 0:
            card["verdict"] = "SUPPORTED"
        elif promising and card["difference_usd"] > 0:
            card["verdict"] = "PROMISING"
        else:
            card["verdict"] = "NOT_SUPPORTED"
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=card["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT", outcome={"net_profit": card["modified"]["net_usd"], "trades": card["modified"]["trades"], "difference_usd": card["difference_usd"], "holm_p": card["holm_p"], "verdict": card["verdict"]},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    totals = {market: {"baseline_net": sum(c["baseline"]["net_usd"] for c in cards if c["market"] == market), "modified_net": sum(c["modified"]["net_usd"] for c in cards if c["market"] == market), "baseline_trades": sum(c["baseline"]["trades"] for c in cards if c["market"] == market), "modified_trades": sum(c["modified"]["trades"] for c in cards if c["market"] == market)} for market in TEST_MARKETS + IN_SAMPLE}
    w.write(OUT / "results.json", {"cards": cards, "totals": totals, "decision_rule": DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    print("✅", {m: {k: round(v, 2) for k, v in t.items()} for m, t in totals.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
