#!/usr/bin/env python3
"""Recompute a finished market study from its saved trades and the admitted minutes.

Trusts nothing in the cards. Replays each traded signal on data truncated at the
signal bar's close, so a signal that needed future bars fails. From version 2 it also
compares the corrected signals with the frozen ones, and MNQ with saved TradingView
entries. Writes verification.json and seals the study with CHECKSUMS.json. Usage:

    .venv/bin/python scripts/verify_htf_market_study.py --market MES
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_market_study as study  # noqa: E402
import verify_research_job as checks  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_signals  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

TOLERANCE = 0.005
SIGNAL_FIELDS = ("signal_time", "direction", "stop", "limit")
SIGNALS = {"v1": w.signals, "v2": research_signals.signals}
CORRECTED_CLOCK = "10:00"


def causal(config, trades, minute, info, problems, replayed, signal_fn=None):
    """Every traded signal must exist, unchanged, without any later minute.

    Signals ignore the exit, so a 3R preset reuses its 2R twin's replay.
    """
    for signal_time in sorted({t["signal_time"] for t in trades}):
        key = (config["family"], config["tf"], signal_time)
        if key not in replayed:
            seen = minute[minute.bar_start_et < pd.Timestamp(signal_time)]
            rows = (signal_fn or w.signals)(config, seen, w.features(seen, config["tf"]), info)
            replayed[key] = [r for r in rows if r["signal_time"] == signal_time]
        match = replayed[key]
        original = next(t for t in trades if t["signal_time"] == signal_time)
        if len(match) != 1 or match[0]["direction"] != original["direction"] or match[0]["stop"] != original["initial_stop"]:
            problems.append(f"{config['id']} {signal_time}: signal changes without future data")


def compare_with_frozen(plan, minute, info, problems):
    """The correction may only add 10:00 signals. Opening-range arming can move later ones."""
    report, frames = [], {tf: w.features(minute, tf) for tf in (5, 15)}
    for family in w.FAMILIES:
        for tf in (5, 15):
            config = {"id": "compare", "family": family, "tf": tf, "exit": "2R", "reward_risk": 2, "htf": True}
            old = {r["signal_time"]: r for r in w.signals(config, minute, frames[tf], info)}
            new = {r["signal_time"]: r for r in research_signals.signals(config, minute, frames[tf], info)}
            added, removed = sorted(set(new) - set(old)), sorted(set(old) - set(new))
            changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
            report.append({"family": family, "tf": tf, "frozen": len(old), "corrected": len(new), "added": len(added),
                           "added_at_1000": sum(k[11:16] == CORRECTED_CLOCK for k in added), "removed": len(removed), "changed": len(changed)})
            if tf == 5 and (added or removed or changed):
                problems.append(f"{family} 5m signals changed, which the correction must not do")
            if tf == 15 and family != "OR_RETEST" and (removed or changed or any(k[11:16] != CORRECTED_CLOCK for k in added)):
                problems.append(f"{family} 15m changed beyond the 10:00 bar")
    return report


def compare_with_native(plan, folder):
    """Saved TradingView entries against every corrected MNQ signal and local trade."""
    report = []
    for preset in plan["presets"]:
        config = preset["config"]
        base = w.read(folder / "runs" / config["id"] / "base.json")
        trades, net = study.native_entries(config)
        native = {t["entry"][:16] for t in trades}
        local_signals = {d["signal_time"][:16] for d in base["decisions"]}
        local_trades = {t["signal_time"][:16] for t in base["trades"]}
        report.append({"preset": config["id"], "native_trades": len(trades), "native_net_usd": net, "local_trades": len(base["trades"]),
                       "local_net_usd": round(sum(t["net_pnl"] for t in base["trades"]), 2),
                       "native_without_local_signal": sorted(native - local_signals),
                       "native_signal_not_filled_locally": sorted((native & local_signals) - local_trades),
                       "local_trade_not_native": sorted(local_trades - native)})
    return report


def verify(market, version=study.VERSION):
    folder = study.study_folder(market, version)
    problems = []
    if w.sha(folder / "registration.json") != (folder / "registration.sha256").read_text().strip():
        problems.append("registration checksum mismatch")
    plan = w.read(folder / "registration.json")
    info = study.load_binding(market)
    if info["sha256"] != plan["data"]["sha256"]:
        problems.append("data differs from the registered binding")
    for name, digest in plan["sources"].items():
        if name != "scripts/run_htf_market_study.py" and w.sha(ROOT / name) != digest:
            problems.append(f"{name} changed since registration")
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if set(minute.session_end_date.astype(str)) != set(info["admitted_sessions"]):
        problems.append("snapshot sessions differ from the admitted list")
    latest = pd.Timestamp(info["admitted_sessions"][-1])
    if pd.to_datetime(minute.session_end_date).max() > latest:
        problems.append("snapshot reaches beyond the admitted window")
    meta = study.MARKETS[market]
    execution.PRODUCTS.update({market: meta})
    checks.TICK, checks.POINT, checks.FEE = meta["tick"], meta["point"], meta["fee"]
    evaluated = set(info["evaluation_sessions"])
    events = registry.read_registry()
    rows, replayed = [], {}
    signal_fn = SIGNALS[plan.get("version", "v1")]
    prior = study.prior_results(market)["presets"] if version != "v1" else {}
    for preset in plan["presets"]:
        config = preset["config"]
        folder_run = folder / "runs" / config["id"]
        card = w.read(folder_run / "card.json")
        base, stress = w.read(folder_run / "base.json"), w.read(folder_run / "stress_3_tick.json")
        checks.check_trades(base["trades"], minute, 1, config["id"], problems)
        checks.check_trades(stress["trades"], minute, 3, config["id"] + " stress", problems)
        net, stress_net = sum(t["net_pnl"] for t in base["trades"]), sum(t["net_pnl"] for t in stress["trades"])
        fees = sum(t["fees"] for t in base["trades"])
        if abs(net - card["net_base_usd"]) > TOLERANCE or abs(stress_net - card["net_3_tick_usd"]) > TOLERANCE:
            problems.append(f"{config['id']}: card net differs from trades")
        if abs(fees - card["fees_usd"]) > TOLERANCE or len(base["trades"]) != card["trades"]:
            problems.append(f"{config['id']}: card fees or trade count differ from trades")
        if not {t["session"] for t in base["trades"] + stress["trades"]} <= evaluated:
            problems.append(f"{config['id']}: trade outside the evaluated sessions")
        if {t["session"] for t in base["trades"]} & set(info["roll_sessions"]):
            problems.append(f"{config['id']}: trade on an excluded roll session")
        risk = replay_account_risk(base["equity_ranges"], base["sessions"], base["metrics"])
        if risk != card["account_risk"]["base"]:
            problems.append(f"{config['id']}: account risk differs on replay")
        if any(t["initial_risk_usd"] > 250 + 1e-7 for t in base["trades"] + stress["trades"]):
            problems.append(f"{config['id']}: opening risk above $250")
        causal(config, base["trades"], minute, info, problems, replayed, signal_fn)
        before = prior.get(f"{config['family']}-{config['tf']}-{config['exit']}")
        if before and config["tf"] == 5 and (before["trades"] != len(base["trades"]) or abs(before["net_base_usd"] - net) > .006):
            problems.append(f"{config['id']}: 5-minute result changed, which the correction must not do")
        registered = [e for e in events if e["event_type"] == "experiment_registration"
                      and e.get("parameters", {}).get("plan_sha256") == preset["plan_sha256"]]
        outcome = [e for e in events if e["event_type"] == "experiment_outcome" and e.get("plan_sha256") == preset["plan_sha256"]]
        if len(registered) != 1 or len(outcome) != 1:
            problems.append(f"{config['id']}: expected one registry registration and outcome")
        elif registered[0]["recorded_at"] >= outcome[0]["recorded_at"]:
            problems.append(f"{config['id']}: registered after its outcome")
        elif outcome[0]["outcome"]["card_sha256"] != w.sha(folder_run / "card.json"):
            problems.append(f"{config['id']}: registry outcome does not match the saved card")
        rows.append({"preset": config["id"], "trades": len(base["trades"]), "net_base_usd": round(net, 2),
                     "net_3_tick_usd": round(stress_net, 2), "fees_usd": round(fees, 2), "account": risk["status"]})
    frozen = compare_with_frozen(plan, minute, info, problems) if version != "v1" else None
    native = compare_with_native(plan, folder) if market == "MNQ" and version != "v1" else None
    return {"market": market, "version": version, "verification": "PASSED" if not problems else "FAILED", "problems": problems,
            "signals_compared_with_frozen": frozen, "mnq_compared_with_native": native,
            "causal_signals_replayed": len(replayed), "presets": rows, "data_sha256": info["sha256"],
            "registry_events": len(events), "broker_execution_enabled": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", required=True, choices=sorted(study.MARKETS))
    parser.add_argument("--version", default=study.VERSION, choices=sorted(SIGNALS))
    args = parser.parse_args()
    report = verify(args.market, args.version)
    folder = study.study_folder(args.market, args.version)
    w.write(folder / "verification.json", report)
    sealed = {str(p.relative_to(folder)): w.sha(p) for p in sorted(folder.rglob("*"))
              if p.is_file() and p.name != "CHECKSUMS.json"}
    (folder / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"{'✅' if not report['problems'] else '❌'} {report['verification']}: {len(report['presets'])} presets, "
          f"{report['causal_signals_replayed']} signals replayed causally, {len(report['problems'])} problems")
    for problem in report["problems"][:20]:
        print(f"⚠️ {problem}")
    return 0 if not report["problems"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
