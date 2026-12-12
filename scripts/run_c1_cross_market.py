#!/usr/bin/env python3
"""Test whether MNQ-C1's prior-session sweep and reclaim appears on SPY, QQQ and IWM.

Uses the frozen trade-first engine unedited, with C1's own registered rules, order type
and 15:55 flat. Nothing is tuned for these markets. The harness must first reproduce the
saved MNQ-C1 ledgers exactly, and only then does it register and download anything.
Development dates only: nothing after 2026-01-02 is requested, and the reserved MNQ-C1
window is never opened. This cannot validate C1, because these dates are already studied
and the markets move together. It asks whether the mechanism carries across markets.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_cross_market.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_cross_market.py
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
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
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/c1_cross_market_v1"
FROZEN = ROOT / "reports/futures/trade_first/v1"
MICRO = ROOT / "reports/futures/trade_first/micro_extension_v1"
MARKETS = {"SPY": "ETF, large caps", "QQQ": "ETF, Nasdaq 100, closest to MNQ", "IWM": "ETF, small caps, closest to M2K"}
PARTITION = pilot.PARTITION
EQUITY = {"tick": .01, "point": 1., "fee": .01}
HYPOTHESIS = ("The prior-session sweep and reclaim that produced MNQ-C1's result reflects market behaviour, not one contract's sample: unchanged C1 rules have positive net after costs on {ticker}. "
              "Development dates only, so this cannot validate C1.")
DECISION_RULE = ("Per market, CARRIES needs at least 30 trades, net above zero at 1 tick, net above zero on the same fills plus 5 bps per side, net above zero without the best trade, and at least 3 active months. "
                 "Under 30 trades is INSUFFICIENT_SAMPLE. Otherwise DOES_NOT_CARRY. The mechanism carries across markets only if at least 2 of 3 are CARRIES. Holm p is reported across all 3. No rule or threshold changes on this result.")


def load_frozen():
    """The frozen engine, loaded as the micro extension loads it. Its file is never edited."""
    protocol = w.read(MICRO / "PROTOCOL.json")
    for path, digest in protocol["bindings"].items():
        if w.sha(ROOT / path) != digest:
            raise SystemExit("⚠️ Frozen binding changed: " + path)
    spec = importlib.util.spec_from_file_location("frozen_trade_first_engine", FROZEN / "engine.py")
    engine = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = engine
    spec.loader.exec_module(engine)
    engine.PRODUCTS.update({"MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}})
    return engine, next(c for c in engine.CONFIGS if c["id"] == "C1")


def reproduce_mnq(engine, config):
    """Same input, same engine: the saved ledgers must come back, trade by trade."""
    info = w.read(MICRO / "DATA_BINDINGS.json")["MNQ"]
    if w.sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("⚠️ MNQ snapshot hash mismatch")
    minute = pd.read_pickle(ROOT / info["snapshot"])
    frames = engine.features(minute)
    rows = engine.signals("MNQ", config, minute, frames, info)
    report = {}
    for slip in (1, 3):
        trades, *_ = engine.run_config("MNQ", config, minute, rows, info, slip)
        with (MICRO / f"results/MNQ/C1/slip{slip}/trades.csv").open(newline="") as handle:
            saved = list(csv.DictReader(handle))
        same = len(saved) == len(trades) and all(s["session"] == t["session"] and s["entry_time"] == t["entry_time"] and abs(float(s["entry"]) - t["entry"]) < 1e-9 and abs(float(s["exit"]) - t["exit"]) < 1e-9 and abs(float(s["net_pnl"]) - t["net_pnl"]) < 1e-6 for s, t in zip(saved, trades))
        report[f"slip{slip}"] = {"trades": len(trades), "saved_trades": len(saved), "net_usd": sum(t["net_pnl"] for t in trades), "identical": same}
    return report


def plan():
    spec = w.sha(FROZEN / "STRATEGY_SPECIFICATIONS.md")
    code = {"engine": w.sha(FROZEN / "engine.py"), "run": w.sha(__file__), "reports": w.sha(reports.__file__)}
    return {"version": "c1_cross_market_v1", "markets": MARKETS, "window": [pilot.START, pilot.END], "partition": PARTITION, "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "spec_sha256": spec, "code_sha256": code, "rules": "C1 unchanged: prior-session sweep and reclaim, IOC at close plus or minus 0.25 ATR, stop beyond the bar, 2R, flat 15:55.",
            "cost_model": {"commission": "$0.005 per share per side", "slippage": "1 and 3 cents, C1's registered scenarios", "sensitivity": "Same fills plus 5 and 10 bps per side", "shorts": "Assumed available with no borrow fee", "share_cap": "Whole shares up to $100,000 at the last warm-up close. Notional can drift above that as prices rise"},
            "routing": {"native": "None. Claude's TradingView grant is read-only.", "external": "Massive REST minute bars for these ETFs, inside the development window.", "unsupported": "Real fills, independent validation."},
            "presets": [{"ticker": t, "config_id": f"TF-C1-CROSS-{t}-v1", "plan_sha256": pilot.digest({"ticker": t, "rules": "C1", "engine": code["engine"], "spec": spec, "window": [pilot.START, pilot.END]})} for t in MARKETS], "broker_execution_enabled": False, "api_spend_usd": 0}


def register(p):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known or (OUT / "registration.json").exists():
        raise SystemExit(f"⚠️ Already registered. See {OUT}. Nothing was repeated.")
    w.write(OUT / "registration.json", p)
    (OUT / "registration.sha256").write_text(w.sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        registry.register_experiment(hypothesis=HYPOTHESIS.format(ticker=row["ticker"]), strategy_id=row["config_id"], spec_sha256=p["spec_sha256"], parameters={"plan_sha256": row["plan_sha256"], "rules": "C1", "decision_rule": DECISION_RULE},
                                     instrument=row["ticker"], timeframe="5m signal, 1m execution", partition=PARTITION, status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))


def raw_rows(ticker):
    rows = []
    for page in sorted((pilot.DATA / "raw" / ticker).glob("page_*.json.gz")):
        rows += json.loads(gzip.decompress(page.read_bytes())).get("results") or []
    return rows


def acquire(ticker, provider, days, evaluation):
    """Reuses SPY's saved pages. Downloads only what is missing, and only inside the window."""
    if (pilot.DATA / "raw" / ticker).exists():
        rows, hashes, splits = raw_rows(ticker), {}, []
    else:
        splits = pilot.splits_in_window(provider, ticker)
        rows, hashes = pilot.download(provider, ticker)
    clean, report = pilot.admit(ticker, rows, days, evaluation)
    report.update(splits_in_window=splits, raw_page_sha256=hashes)
    if splits:
        report.update(eligible=False, reason="Split in window, and bars are unadjusted")
    if not report["eligible"]:
        return None, None, report
    et = pd.to_datetime(pd.Series([r["t"] for r in rows], dtype="int64"), unit="ms", utc=True).dt.tz_convert("America/New_York")
    minutes = et.dt.hour * 60 + et.dt.minute
    scheduled = sorted(set(et[(minutes >= replay_engine.OPENING_MINUTE) & (minutes <= replay_engine.LAST_MINUTE)].dt.strftime("%Y-%m-%d")))
    return clean, scheduled, report


def classify(stats, same_5, months):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if stats["net_usd"] > 0 and same_5["net_usd"] > 0 and stats["net_without_best_trade_usd"] > 0 and months >= 3:
        return "CARRIES"
    return "DOES_NOT_CARRY"


def thirds(trades, sessions):
    days = [s["session"] for s in sessions]
    edges = [0, len(days) // 3, 2 * len(days) // 3, len(days)]
    out = []
    for a, b in zip(edges, edges[1:]):
        span = set(days[a:b])
        out.append(sum(t["net_pnl"] for t in trades if t["session"] in span))
    return out


def causal_sample(engine, config, ticker, minute, info, rows, limit=25):
    """Each sampled signal must exist, unchanged, on data cut at its own close."""
    problems = 0
    checked = 0
    sampled = rows[:: max(1, len(rows) // limit)][:limit]
    for row in sampled:
        cut = minute[minute.bar_start_et < pd.Timestamp(row["signal_time"])]
        again = engine.signals(ticker, config, cut, engine.features(cut), info)
        match = [r for r in again if r["signal_time"] == row["signal_time"]]
        checked += 1
        if not match or any(match[0][k] != row[k] for k in ("direction", "stop", "limit", "signal_close")):
            problems += 1
    return {"signals_checked": checked, "problems": problems}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    p = plan()
    if args.plan:
        print(f"🎯 {[x['config_id'] for x in p['presets']]} on {pilot.START} to {pilot.END}. Nothing registered.")
        return 0
    engine, config = load_frozen()
    reproduced = reproduce_mnq(engine, config)
    print("🔁 Saved MNQ-C1:", reproduced, flush=True)
    if not all(r["identical"] for r in reproduced.values()):
        raise SystemExit("⚠️ The harness did not reproduce the saved MNQ-C1 ledgers. Nothing was registered or downloaded.")
    register(p)
    print("✅ Registered before downloading any new price data", flush=True)
    binding = w.binding()
    provider = pilot.Provider()
    cards, admissions = [], {}
    for row in p["presets"]:
        ticker = row["ticker"]
        minute, scheduled, admission = acquire(ticker, provider, list(binding["admitted_sessions"]), list(binding["evaluation_sessions"]))
        admissions[ticker] = admission
        print(f"{'✅' if admission['eligible'] else '⚠️'} {ticker}: {admission.get('clean_evaluation_sessions')} clean evaluation sessions, splits {len(admission['splits_in_window'])}", flush=True)
        if minute is None:
            continue
        days = sorted(minute.session_end_date.unique())
        info = {"scheduled_sessions": [d for d in scheduled if days[0] <= d <= days[-1]], "evaluation_sessions": days[pilot.WARMUP_SESSIONS:], "roll_sessions": []}
        last_warmup_close = float(minute[minute.session_end_date.eq(days[pilot.WARMUP_SESSIONS - 1])].close.iloc[-1])
        engine.PRODUCTS[ticker] = {**EQUITY, "max_qty": int(100000 // last_warmup_close)}
        frames = engine.features(minute)
        rows = engine.signals(ticker, config, minute, frames, info)
        runs = {}
        for slip in (1, 3):
            trades, decisions, sessions, equity, account = engine.run_config(ticker, config, minute, rows, info, slip)
            runs[slip] = {"trades": trades, "decisions": decisions, "sessions": sessions, "equity_ranges": equity, "metrics": engine.metrics(trades, sessions, equity, account), "account_status": account.status}
        base = runs[1]
        stats = reports.trade_statistics(base["trades"], base["sessions"])
        same = {str(b): reports.same_fill_bps(base["trades"], b, 1.) for b in (5, 10)}
        months = {}
        for t in base["trades"]:
            months[t["session"][:7]] = months.get(t["session"][:7], 0.0) + t["net_pnl"]
        regimes = pilot.session_regimes(minute)
        by_regime = {}
        for t in base["trades"]:
            entry = by_regime.setdefault(regimes.get(t["session"], "unclassified"), {"trades": 0, "net_usd": 0.0})
            entry["trades"] += 1
            entry["net_usd"] += t["net_pnl"]
        card = {"id": row["config_id"], "ticker": ticker, "description": MARKETS[ticker], "plan_sha256": row["plan_sha256"], "signals": len(rows), "evaluation_sessions": len(info["evaluation_sessions"]), "statistics": stats, "same_fill_cost": same, "three_cent_run": {"trades": len(runs[3]["trades"]), "net_usd": sum(t["net_pnl"] for t in runs[3]["trades"]), "account_status": runs[3]["account_status"]},
                "gap_risk": reports.gap_risk(base["trades"]), "thirds_net_usd": thirds(base["trades"], base["sessions"]), "monthly_net_usd": months, "by_regime": by_regime, "signal_dispositions": dict(Counter(str(d["disposition"]) for d in base["decisions"])), "ambiguous_stop_target_bars": base["metrics"]["ambiguous_stop_target_bars"], "account_status": base["account_status"],
                "causality": causal_sample(engine, config, ticker, minute, info, rows), "disposition": classify(stats, same["5"], len(months))}
        cards.append(card)
        w.write(OUT / "runs" / row["config_id"] / "base.json", base)
        w.write(OUT / "runs" / row["config_id"] / "stress_3_cents.json", runs[3])
        w.write(OUT / "runs" / row["config_id"] / "card.json", card)
        print(f"📊 {ticker}: {stats['trades']} trades, net {stats['net_usd']:.2f}, +5bps {same['5']['net_usd']:.2f}, +10bps {same['10']['net_usd']:.2f}, PF {stats['profit_factor']}, {card['disposition']}, causality {card['causality']}", flush=True)
    for card, adjusted in zip(cards, pilot.holm([c["statistics"]["sign_flip_p_uncorrected"] for c in cards])):
        card["holm_p"] = adjusted
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=card["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT", outcome={"net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"], "same_fill_5bps": card["same_fill_cost"]["5"]["net_usd"], "disposition": card["disposition"], "holm_p": adjusted},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    carried = sum(c["disposition"] == "CARRIES" for c in cards)
    w.write(OUT / "results.json", {"cards": cards, "reproduced_mnq_c1": reproduced, "admissions": admissions, "provider_requests": provider.requests, "carries_count": carried, "verdict": "MECHANISM_CARRIES_ACROSS_MARKETS" if carried >= 2 else "MECHANISM_DOES_NOT_CARRY_UNDER_THESE_RULES", "decision_rule": DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    print(f"✅ {carried} of {len(cards)} carry. {provider.requests} requests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
