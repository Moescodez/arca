#!/usr/bin/env python3
"""`cross_market_families_v1`: A2, B3 and C1, unchanged, on six stocks and ETFs. Run once.

Fifteen new configurations on the frozen trade-first engine, plus three C1 results reused
from their sealed files without rerunning. Preflight opens no outcome. Registration comes
before any signal. No parameter changes on results. Development dates only. No TradingView
or broker access. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_families.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_families.py --preflight
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_families.py --run
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_families.py --verify
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_c1_cross_market as c1  # noqa: E402
import run_cross_market_pilot as pilot  # noqa: E402
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
OUT = BASE / "cross_market_families_v1"
MICRO = ROOT / "reports/futures/trade_first/micro_extension_v1"
C1_DIR = BASE / "c1_cross_market_v1"
PARTITION = pilot.PARTITION
MARKETS = {"SPY": "ETF, large caps", "QQQ": "ETF, Nasdaq 100", "IWM": "ETF, small caps", "SMH": "ETF, semiconductors", "NVDA": "Stock, semiconductors", "JPM": "Stock, financials"}
SETUPS = {"A2": "Breakout and retest", "B3": "Trend continuation", "C1": "Failed breakout and reclaim"}
REUSED = ("SPY", "QQQ", "IWM")  # C1 already ran here. Reused, not rerun.
EQUITY = {"tick": .01, "point": 1., "fee": .01}
CAUSAL_SAMPLE = 10
HYPOTHESIS = ("Unchanged {setup} behaves differently by market structure, and has favourable net behaviour after costs on {ticker}. Exploratory: these dates are already studied through correlated markets.")
DECISION_RULE = ("Fixed before any signal. INSUFFICIENT_SAMPLE under 30 trades. FURTHER_TESTING_JUSTIFIED needs at least 50 trades, positive net at base costs, positive net on the same fills plus 2 bps per side, positive net without the best trade, and at least 3 active months. "
                 "EXPLORATORY_CANDIDATE has at least 30 trades and positive net with and without the best trade, but misses the fuller test. FAILED_ECONOMIC_HYPOTHESIS has at least 30 trades and non-positive net, or non-positive net without the best trade. "
                 "Holm is reported across the 15. Bonferroni across every registered trial is also reported, and neither is evidence of an edge. No parameter, market or threshold changes on results.")


def classify(stats, same_2, months):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if stats["net_usd"] <= 0 or stats["net_without_best_trade_usd"] <= 0:
        return "FAILED_ECONOMIC_HYPOTHESIS"
    if stats["trades"] >= 50 and same_2["net_usd"] > 0 and months >= 3:
        return "FURTHER_TESTING_JUSTIFIED"
    return "EXPLORATORY_CANDIDATE"


def d1_exposure(trades, bars, tick):
    """The frozen engine books a stop when a stop and target share a minute. Separates what bars can and cannot settle.

    D1: the minute opened through the target, so the target certainly came first. Other ambiguous
    minutes are truly unresolved. Returns both, and net with each resolved in the trade's favour.
    """
    rows = []
    for t in trades:
        if not t["ambiguous_stop_target"]:
            continue
        d, qty = t["direction"], t["quantity"]
        minute = bars[t["exit_time"]]
        d1 = d * (minute["open"] - t["target"]) >= tick - 1e-9
        better = d * (t["target"] - t["entry"]) * EQUITY["point"] * qty - t["fees"]
        rows.append({"session": t["session"], "exit_time": t["exit_time"], "class": "D1_OPEN_THROUGH_TARGET" if d1 else "UNRESOLVED_INSIDE_MINUTE", "net_booked_usd": t["net_pnl"], "net_if_target_first_usd": better})
    net = sum(t["net_pnl"] for t in trades)
    d1_gain = sum(r["net_if_target_first_usd"] - r["net_booked_usd"] for r in rows if r["class"] == "D1_OPEN_THROUGH_TARGET")
    all_gain = sum(r["net_if_target_first_usd"] - r["net_booked_usd"] for r in rows)
    return {"ambiguous_trades": len(rows), "d1_trades": sum(r["class"] == "D1_OPEN_THROUGH_TARGET" for r in rows), "unresolved_trades": sum(r["class"] == "UNRESOLVED_INSIDE_MINUTE" for r in rows), "net_booked_usd": net, "net_with_d1_corrected_usd": net + d1_gain, "net_if_all_ambiguous_favour_target_usd": net + all_gain, "rows": rows}


def ledger_problems(trades, bars, limits, tick, cap_qty):
    """Independent arithmetic on each trade, from the bars and the rules. Does not call the engine."""
    problems = []
    for t in trades:
        d, qty = t["direction"], t["quantity"]
        minute = bars.get(t["entry_time"])
        if minute is None:
            problems.append(f"{t['session']}: entry minute not in the data")
            continue
        expected_entry = c1.pilot.execution.tickround(minute["open"] + d * tick, tick, d)
        if abs(t["entry"] - expected_entry) > 1e-9:
            problems.append(f"{t['session']}: entry {t['entry']} is not the open plus one tick")
        if t["entry_time"] != t["signal_time"]:
            problems.append(f"{t['session']}: entry is not at the signal bar's close")
        if d * (t["entry"] - limits[t["signal_time"]]) > 1e-9:
            problems.append(f"{t['session']}: entry beyond the limit")
        if qty > cap_qty or qty < 1:
            problems.append(f"{t['session']}: quantity {qty} outside the cap")
        gross = d * (t["exit"] - t["entry"]) * EQUITY["point"] * qty
        if abs(gross - t["gross_pnl"]) > 1e-6 or abs(t["fees"] - EQUITY["fee"] * qty) > 1e-9 or abs(t["net_pnl"] - (gross - t["fees"])) > 1e-6:
            problems.append(f"{t['session']}: P&L arithmetic mismatch")
        if t["session"] > pilot.END or t["session"] < pilot.START:
            problems.append(f"{t['session']}: outside the development window")
    return problems


def load_market(ticker):
    """Rebuilt from the saved pages, with their hashes checked. No request."""
    binding = w.binding()
    rows = c1.raw_rows(ticker)
    clean, report = pilot.admit(ticker, rows, list(binding["admitted_sessions"]), list(binding["evaluation_sessions"]))
    if clean is None:
        return None, None, report
    replay_engine.MinuteData(clean)  # Refuses disorder, duplicates, bad geometry, wrong time zone.
    et = pd.to_datetime(pd.Series([r["t"] for r in rows], dtype="int64"), unit="ms", utc=True).dt.tz_convert("America/New_York")
    minutes = et.dt.hour * 60 + et.dt.minute
    scheduled = sorted(set(et[(minutes >= replay_engine.OPENING_MINUTE) & (minutes <= replay_engine.LAST_MINUTE)].dt.strftime("%Y-%m-%d")))
    return clean, scheduled, report


def saved_page_hashes(ticker):
    for path in (pilot.OUT / "admission.json", C1_DIR / "results.json"):
        record = w.read(path).get("admissions", {}).get(ticker, {})
        if record.get("raw_page_sha256"):
            return record["raw_page_sha256"]
    return {}


def preflight():
    """Everything that must hold before an outcome exists. Opens no strategy result on any new market."""
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "licensing": {}, "reference_reproduction": {}, "markets": {}}
    assessment = (ROOT / "docs/MASSIVE_LICENSING_ASSESSMENT.md").read_text()
    report["licensing"] = {"owner_statement_recorded": "the owner states this is resolved" in assessment, "written_scope_on_file": False, "note": "The owner states the licensing is resolved and approved this batch. Massive's written scope is not on file, so this is recorded as owner-attested, not independently verified."}
    engine, _ = c1.load_frozen()
    for code in SETUPS:
        config = next(c for c in engine.CONFIGS if c["id"] == code)
        info = w.read(MICRO / "DATA_BINDINGS.json")["MNQ"]
        minute = pd.read_pickle(ROOT / info["snapshot"])
        frames = engine.features(minute)
        rows = engine.signals("MNQ", config, minute, frames, info)
        result = {}
        for slip in (1, 3):
            trades, *_ = engine.run_config("MNQ", config, minute, rows, info, slip)
            with (MICRO / f"results/MNQ/{code}/slip{slip}/trades.csv").open(newline="") as handle:
                saved = list(csv.DictReader(handle))
            same = len(saved) == len(trades) and all(s["session"] == t["session"] and s["entry_time"] == t["entry_time"] and abs(float(s["entry"]) - t["entry"]) < 1e-9 and abs(float(s["exit"]) - t["exit"]) < 1e-9 and abs(float(s["net_pnl"]) - t["net_pnl"]) < 1e-6 and s["exit_reason"] == t["exit_reason"] for s, t in zip(saved, trades))
            result[f"slip{slip}"] = {"trades": len(trades), "saved": len(saved), "net_usd": sum(t["net_pnl"] for t in trades), "identical": same}
        report["reference_reproduction"][code] = result
        print(f"🔁 MNQ {code}: {result}", flush=True)
    reproduced = all(v["identical"] for r in report["reference_reproduction"].values() for v in r.values())
    provider = pilot.Provider()
    for ticker in MARKETS:
        problems = []
        hashes = saved_page_hashes(ticker)
        pages = sorted((pilot.DATA / "raw" / ticker).glob("page_*.json.gz"))
        if not pages or not hashes or any(w.sha(p) != hashes.get(p.name) for p in pages):
            problems.append("Raw page hashes do not match the saved admission")
        clean, scheduled, admission = load_market(ticker)
        if clean is None:
            problems.append(admission.get("reason", "Not admitted"))
        else:
            if clean.session_end_date.max() > pilot.END or clean.session_end_date.min() < pilot.START:
                problems.append("Data falls outside the development window")
            if not admission["eligible"]:
                problems.append("Fewer than 90% clean evaluation sessions")
        splits = pilot.splits_in_window(provider, ticker)
        if splits:
            problems.append("Split in the window, and bars are unadjusted")
        payload = provider.get(f"{pilot.BASE_URL}/v3/reference/dividends", {"ticker": ticker, "ex_dividend_date.gte": pilot.START, "ex_dividend_date.lte": pilot.END, "limit": 50})
        dividends = [{"ex_date": x.get("ex_dividend_date"), "cash": x.get("cash_amount")} for x in payload.get("results", [])]
        last_warmup = None if clean is None else float(clean[clean.session_end_date.eq(sorted(clean.session_end_date.unique())[pilot.WARMUP_SESSIONS - 1])].close.iloc[-1])
        report["markets"][ticker] = {"description": MARKETS[ticker], "problems": problems, "eligible": not problems and reproduced, "clean_evaluation_sessions": admission.get("clean_evaluation_sessions"), "excluded_sessions": admission.get("short_sessions_excluded"), "minutes_with_sub_penny_prices": admission.get("minutes_with_sub_penny_prices"),
                                     "splits_in_window": splits, "dividends_in_window": dividends, "last_warmup_close": last_warmup, "share_cap": None if last_warmup is None else int(100000 // last_warmup), "adjustment": "Unadjusted prices. No split. Dividends unadjusted, so trades on ex-dates are reported apart."}
        print(f"{'✅' if not problems else '⚠️'} {ticker}: clean sessions {admission.get('clean_evaluation_sessions')}, splits {len(splits)}, dividends {len(dividends)}, share cap {report['markets'][ticker]['share_cap']}, problems {problems}", flush=True)
    report["costs"] = {"commission": "$0.005 per share per side, the frozen equity value. Its $1 per order minimum is reported as an extra", "slippage": "1 cent per side, on market-type fills", "not_modelled": "Exchange and regulatory fees, and the bid-ask spread beyond slippage", "sensitivity": "Same fills plus 2 and 5 bps per side"}
    report["sizing"] = {"risk": "Frozen engine: min($250, 0.5% of balance, daily and floor limits), whole shares, 1% of the prior 5 minutes' volume", "share_cap": "$100,000 at the last warm-up close. Notional can drift above it as prices rise, and the report shows how often"}
    report["shorts"] = {"assumption": "Borrow assumed available at no fee", "evidence": "None. Historical locates are not on file. These are liquid names, but that is not proof. Long and short are reported apart."}
    report["requests"] = provider.requests
    report["passed"] = reproduced
    w.write(OUT / "preflight.json", report)
    print(f"{'✅' if reproduced else '⚠️'} Preflight written. Reference reproduced: {reproduced}. Eligible: {[t for t, m in report['markets'].items() if m['eligible']]}. {provider.requests} reference requests.")
    return 0 if reproduced else 1


def configurations(eligible):
    return [{"ticker": t, "setup": s, "config_id": f"TF-FAMILY-{t}-{s}-v1"} for t in eligible for s in SETUPS if not (s == "C1" and t in REUSED)]


def plan():
    code = {"engine": w.sha(c1.FROZEN / "engine.py"), "run": w.sha(__file__), "reports": w.sha(reports.__file__)}
    spec = w.sha(c1.FROZEN / "STRATEGY_SPECIFICATIONS.md")
    rows = []
    for row in configurations(list(MARKETS)):
        rows.append({**row, "plan_sha256": pilot.digest({"config": row["config_id"], "engine": code["engine"], "spec": spec, "rule": DECISION_RULE, "window": [pilot.START, pilot.END]})})
    return {"version": "cross_market_families_v1", "markets": MARKETS, "setups": SETUPS, "presets": rows, "reused": {t: f"TF-C1-CROSS-{t}-v1" for t in REUSED}, "window": [pilot.START, pilot.END], "partition": PARTITION, "decision_rule": DECISION_RULE, "spec_sha256": spec, "code_sha256": code, "cost_model": {"commission": "$0.005 per share per side", "slippage": "1 and 3 cents, the registered scenarios", "same_fill_sensitivity_bps": [2, 5]},
            "routing": {"native": "None.", "external": "Saved Massive minute bars for these six markets only.", "unsupported": "Real fills, borrow, independent validation."}, "broker_execution_enabled": False, "api_spend_usd": 0}


def trade_mechanics(trades, regimes, dividends, tick):
    stops = [t for t in trades if t["exit_reason"] in ("STOP", "GAP_STOP", "TRAIL_STOP")]
    by_exit = {}
    for t in trades:
        row = by_exit.setdefault(t["exit_reason"], {"trades": 0, "net_usd": 0.0, "r": []})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
        row["r"].append(t["net_r"])
    for row in by_exit.values():
        row["mean_r"] = sum(row.pop("r")) / row["trades"]
    distance = sorted(abs(t["entry"] - t["initial_stop"]) / t["entry"] * 1e4 for t in trades)
    middle = distance[len(distance) // 2] if distance else None
    narrow = [t for t in trades if abs(t["entry"] - t["initial_stop"]) / t["entry"] * 1e4 <= (middle or 0)]
    wide = [t for t in trades if abs(t["entry"] - t["initial_stop"]) / t["entry"] * 1e4 > (middle or 0)]
    regime, hours = {}, {}
    for t in trades:
        a = regime.setdefault(regimes.get(t["session"], "unclassified"), {"trades": 0, "net_usd": 0.0})
        a["trades"] += 1
        a["net_usd"] += t["net_pnl"]
        b = hours.setdefault(t["entry_time"][11:13] + ":00", {"trades": 0, "net_usd": 0.0})
        b["trades"] += 1
        b["net_usd"] += t["net_pnl"]
    ex = [t for t in trades if t["session"] in dividends]
    return {"by_exit": by_exit, "median_stop_bps": middle, "narrow_half_net_usd": sum(t["net_pnl"] for t in narrow), "wide_half_net_usd": sum(t["net_pnl"] for t in wide), "stops_that_first_reached_1r": sum(t["mfe_lower_points"] >= abs(t["entry"] - t["initial_stop"]) for t in stops), "stops": len(stops), "by_regime": regime, "by_entry_hour": dict(sorted(hours.items())),
            "median_notional_usd": sorted(t["entry"] * t["quantity"] for t in trades)[len(trades) // 2] if trades else None, "trades_above_100k_notional": sum(t["entry"] * t["quantity"] > 100000 for t in trades), "ex_dividend_trades": len(ex), "ex_dividend_net_usd": sum(t["net_pnl"] for t in ex), "commission_minimum_extra_usd": sum(max(0.0, 2.0 - t["fees"]) for t in trades)}


def cell(trades, sessions, decisions, stress, ticker, setup, regimes, dividends, bars, tick):
    stats = reports.trade_statistics(trades, sessions)
    same = {str(b): reports.same_fill_bps(trades, b, 1.) for b in (2, 5)}
    months = {}
    for t in trades:
        months[t["session"][:7]] = months.get(t["session"][:7], 0.0) + t["net_pnl"]
    turnover = sum((t["entry"] + t["exit"]) * t["quantity"] for t in trades)
    d1 = d1_exposure(trades, bars, tick) if setup != "B3" else {"ambiguous_trades": 0, "d1_trades": 0, "unresolved_trades": 0, "net_booked_usd": stats["net_usd"], "net_with_d1_corrected_usd": stats["net_usd"], "net_if_all_ambiguous_favour_target_usd": stats["net_usd"], "rows": [], "note": "B3 has no fixed target, so D1 cannot arise"}
    base_row = reports.eligibility_row("1 cent", trades, decisions)
    stress_row = reports.eligibility_row("3 cents", stress["trades"], stress["decisions"])
    return {"market": ticker, "description": MARKETS[ticker], "setup": setup, "family": SETUPS[setup], "statistics": stats, "same_fill_cost": same, "breakeven_extra_bps_per_side": (stats["net_usd"] / turnover * 1e4) if turnover else None, "active_months": len(months), "positive_months": sum(v > 0 for v in months.values()), "monthly_net_usd": months,
            "fill_eligibility": {"signals": base_row["signals"], "fills_1_cent": base_row["fills"], "fills_3_cents": stress_row["fills"], "net_3_cents_usd": stress_row["net_usd"], "outcomes_1_cent": base_row["outcomes"], "outcomes_3_cents": stress_row["outcomes"]}, "gap_risk": reports.gap_risk(trades), "d1": d1, "mechanics": trade_mechanics(trades, regimes, dividends, tick), "thirds_net_usd": c1.thirds(trades, sessions), "disposition": classify(stats, same["2"], len(months))}


def write_ledger(path, trades):
    columns = ["session", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason", "quantity", "initial_risk_usd", "gross_pnl", "fees", "net_pnl", "net_r", "mfe_lower_points", "mae_lower_points", "ambiguous_stop_target", "cumulative_net"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(trades)


def run():
    if (OUT / "results.json").exists():
        raise SystemExit("⚠️ Results exist. This batch runs once.")
    preflight_report = w.read(OUT / "preflight.json")
    if not preflight_report["passed"]:
        raise SystemExit("⚠️ Preflight did not pass. Nothing was run.")
    eligible = [t for t, m in preflight_report["markets"].items() if m["eligible"]]
    p = plan()
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known:
        raise SystemExit("⚠️ Already registered. Nothing was repeated.")
    w.write(OUT / "registration.json", p)
    (OUT / "registration.sha256").write_text(w.sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        if row["ticker"] in eligible:
            registry.register_experiment(hypothesis=HYPOTHESIS.format(setup=row["setup"], ticker=row["ticker"]), strategy_id=row["config_id"], spec_sha256=p["spec_sha256"], parameters={"plan_sha256": row["plan_sha256"], "setup": row["setup"], "decision_rule": DECISION_RULE},
                                         instrument=row["ticker"], timeframe="1m" if row["setup"] == "A2" else "5m", partition=PARTITION, status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered before computing any signal. Eligible: {eligible}", flush=True)
    engine, _ = c1.load_frozen()
    configs = {c["id"]: c for c in engine.CONFIGS}
    cards = []
    for ticker in eligible:
        minute, scheduled, _ = load_market(ticker)
        days = sorted(minute.session_end_date.unique())
        info = {"scheduled_sessions": [d for d in scheduled if days[0] <= d <= days[-1]], "evaluation_sessions": days[pilot.WARMUP_SESSIONS:], "roll_sessions": []}
        meta = preflight_report["markets"][ticker]
        engine.PRODUCTS[ticker] = {**EQUITY, "max_qty": meta["share_cap"]}
        frames = engine.features(minute)
        regimes = pilot.session_regimes(minute)
        dividends = {d["ex_date"] for d in meta["dividends_in_window"]}
        bars = {t.isoformat(): {"open": o} for t, o in zip(minute.bar_start_et, minute.open)}
        for row in [r for r in p["presets"] if r["ticker"] == ticker]:
            config = configs[row["setup"]]
            signals = engine.signals(ticker, config, minute, frames, info)
            base_trades, base_decisions, sessions, equity, account = engine.run_config(ticker, config, minute, signals, info, 1)
            stress_trades, stress_decisions, *_ = engine.run_config(ticker, config, minute, signals, info, 3)
            card = {"id": row["config_id"], "plan_sha256": row["plan_sha256"], "reused": False, **cell(base_trades, sessions, base_decisions, {"trades": stress_trades, "decisions": stress_decisions}, ticker, row["setup"], regimes, dividends, bars, EQUITY["tick"]), "account_status": account.status, "causality": c1.causal_sample(engine, config, ticker, minute, info, signals, limit=CAUSAL_SAMPLE)}
            target = OUT / "runs" / row["config_id"]
            w.write(target / "base.json", {"trades": base_trades, "decisions": base_decisions, "sessions": sessions, "account_status": account.status})
            write_ledger(target / "trades.csv", base_trades)
            card["ledger"] = str((target / "trades.csv").relative_to(ROOT))
            card["ledger_sha256"] = w.sha(target / "trades.csv")
            w.write(target / "card.json", card)
            cards.append(card)
            s = card["statistics"]
            print(f"📊 {ticker} {row['setup']}: {s['trades']} trades, net {s['net_usd']:.2f}, +2bps {card['same_fill_cost']['2']['net_usd']:.2f}, DD {s['max_drawdown_closed_usd']:.0f}, {card['disposition']}, causal {card['causality']}", flush=True)
        if "C1" in SETUPS and ticker in REUSED:
            folder = C1_DIR / "runs" / f"TF-C1-CROSS-{ticker}-v1"
            seals = w.read(C1_DIR / "CHECKSUMS.json")
            if seals.get(f"runs/TF-C1-CROSS-{ticker}-v1/base.json") != w.sha(folder / "base.json"):
                raise SystemExit("⚠️ Reused C1 file failed its checksum: " + ticker)
            saved = w.read(folder / "base.json")
            stress = w.read(folder / "stress_3_cents.json")
            card = {"id": f"TF-C1-CROSS-{ticker}-v1", "reused": True, **cell(saved["trades"], saved["sessions"], saved["decisions"], stress, ticker, "C1", regimes, dividends, bars, EQUITY["tick"]), "account_status": saved["account_status"]}
            write_ledger(OUT / "runs" / card["id"] / "trades.csv", saved["trades"])
            card["ledger"] = str((OUT / "runs" / card["id"] / "trades.csv").relative_to(ROOT))
            card["ledger_sha256"] = w.sha(OUT / "runs" / card["id"] / "trades.csv")
            cards.append(card)
            print(f"♻️ {ticker} C1 reused: {card['statistics']['trades']} trades, net {card['statistics']['net_usd']:.2f}, {card['disposition']}", flush=True)
    new = [c for c in cards if not c["reused"]]
    total_trials = sum(1 for e in registry.read_registry() if e["event_type"] == "experiment_registration")
    for card, adjusted in zip(new, pilot.holm([c["statistics"]["sign_flip_p_uncorrected"] for c in new])):
        card["holm_p_15"] = adjusted
        raw = card["statistics"]["sign_flip_p_uncorrected"]
        card["bonferroni_p_all_registered"] = None if raw is None else min(1.0, raw * total_trials)
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=card["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT", outcome={"net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"], "same_fill_2bps": card["same_fill_cost"]["2"]["net_usd"], "disposition": card["disposition"], "holm_p_15": adjusted, "ledger_sha256": card["ledger_sha256"]},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    w.write(OUT / "results.json", {"cards": cards, "registered_trials_including_this_batch": total_trials, "eligible_markets": eligible, "decision_rule": DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    print(f"✅ {len(new)} new and {len(cards) - len(new)} reused. {total_trials} registered trials in all.")
    return 0


def verify():
    """Recompute every new configuration and check every ledger by arithmetic. Adds no trial."""
    results = w.read(OUT / "results.json")
    preflight_report = w.read(OUT / "preflight.json")
    engine, _ = c1.load_frozen()
    configs = {c["id"]: c for c in engine.CONFIGS}
    problems, recomputed, arithmetic, rows = [], 0, 0, []
    for ticker in results["eligible_markets"]:
        minute, scheduled, _ = load_market(ticker)
        days = sorted(minute.session_end_date.unique())
        info = {"scheduled_sessions": [d for d in scheduled if days[0] <= d <= days[-1]], "evaluation_sessions": days[pilot.WARMUP_SESSIONS:], "roll_sessions": []}
        cap = preflight_report["markets"][ticker]["share_cap"]
        engine.PRODUCTS[ticker] = {**EQUITY, "max_qty": cap}
        frames = engine.features(minute)
        bars = {t.isoformat(): {"open": o} for t, o in zip(minute.bar_start_et, minute.open)}
        for card in (c for c in results["cards"] if c["market"] == ticker):
            saved = w.read(ROOT / "reports/futures/claude_research" / ("c1_cross_market_v1" if card["reused"] else "cross_market_families_v1") / "runs" / card["id"] / "base.json")
            limits = {d["signal_time"]: d["limit"] for d in saved["decisions"]}
            found = ledger_problems(saved["trades"], bars, limits, EQUITY["tick"], cap)
            arithmetic += len(saved["trades"])
            problems += [f"{card['id']}: {x}" for x in found[:3]]
            if card["reused"]:
                continue
            config = configs[card["setup"]]
            signals = engine.signals(ticker, config, minute, frames, info)
            trades, *_ = engine.run_config(ticker, config, minute, signals, info, 1)
            recomputed += 1
            same = [t["net_pnl"] for t in trades] == [t["net_pnl"] for t in saved["trades"]]
            if not same:
                problems.append(f"{card['id']}: recomputed ledger differs")
            rows.append({"id": card["id"], "identical_on_recompute": same, "ledger_sha256": card["ledger_sha256"], "ledger_hash_matches_file": w.sha(ROOT / card["ledger"]) == card["ledger_sha256"], "causality": card["causality"]})
            problems += [] if card["causality"]["problems"] == 0 else [f"{card['id']}: causal check failed"]
    outcome = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "new_recomputed": recomputed, "trades_checked_by_arithmetic": arithmetic, "rows": rows, "registry_chain": "See arca_status", "note": "A repeat of registered configurations for verification. No new trial."}
    w.write(OUT / "verification.json", outcome)
    print({k: outcome[k] for k in ("verification", "new_recomputed", "trades_checked_by_arithmetic")}, problems[:8])
    return 0 if not problems else 1


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ("plan", "preflight", "run", "verify"):
        group.add_argument(f"--{name}", action="store_true")
    args = parser.parse_args()
    if args.plan:
        print(f"🎯 {len(plan()['presets'])} new configurations, 3 reused. Nothing registered.")
        return 0
    return preflight() if args.preflight else run() if args.run else verify()


if __name__ == "__main__":
    raise SystemExit(main())
