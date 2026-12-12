#!/usr/bin/env python3
"""`c1_earlier_window_v1`: C1, unchanged, on the six stock and ETF markets over 2024-11-04 to 2025-03-14.

Asks whether the result of `cross_market_families_v1` holds in a different period that
includes the early-2025 selloff. Same frozen engine, rules, costs, sizing, account model and
category thresholds. Six configurations, fixed here before any price data is requested. The
harness first reproduces the saved MNQ-C1 ledgers, then registers, then requests data. It
requests nothing before 2024-11-04, so the reserved MNQ-C1 window (2023-11-01 to 2024-10-25)
is never opened, and nothing after 2025-03-14, where the earlier equity studies begin. These
dates are consumed for futures research, so this is exploratory and validates nothing. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_earlier_window.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_earlier_window.py --acquire
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_earlier_window.py --run
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_c1_earlier_window.py --verify
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_c1_cross_market as c1  # noqa: E402
import run_cross_market_families as families  # noqa: E402
import run_cross_market_pilot as pilot  # noqa: E402
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

BASE = ROOT / "reports/futures/claude_research"
OUT = BASE / "c1_earlier_window_v1"
PRIOR = BASE / "cross_market_families_v1"
DATA = ROOT / "data/equity_earlier_v1"
START, END = "2024-11-04", "2025-03-14"
RESERVED_MNQ_C1 = ("2023-11-01", "2024-10-25")
PARTITION = "earlier_development_20241104_20250314"
MARKETS = families.MARKETS
EQUITY = families.EQUITY
WARMUP_SESSIONS = pilot.WARMUP_SESSIONS
MIN_CLEAN_WARMUP = 15
CAUSAL_SAMPLE = 10
# NYSE, fixed from the published schedule before any data. Checked against the data, not taken from it.
CLOSED = ("2024-11-28", "2024-12-25", "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17")
EARLY_CLOSE = ("2024-11-29", "2024-12-24")
HYPOTHESIS = ("Unchanged C1 has positive net after costs on {ticker} over 2024-11-04 to 2025-03-14, a period that includes the early-2025 selloff, as it did over 2025-04-14 to 2026-01-02. "
              "Exploratory: these dates are consumed for futures research, so this validates nothing.")
DECISION_RULE = ("Fixed before any data. Per market, the categories and thresholds of cross_market_families_v1, unchanged: INSUFFICIENT_SAMPLE under 30 trades; FAILED_ECONOMIC_HYPOTHESIS for non-positive net, "
                 "or non-positive net without the best trade; FURTHER_TESTING_JUSTIFIED for at least 50 trades, positive net on the same fills plus 2 bps per side, and at least 3 active months; otherwise EXPLORATORY_CANDIDATE. "
                 "Across markets: HOLDS needs pooled net above zero, at least 4 of the eligible markets net above zero, and pooled net above zero on the same fills plus 2 bps. MIXED is pooled net above zero without the rest. "
                 "DOES_NOT_HOLD is pooled net at or below zero. NVDA-C1 keeps FURTHER_TESTING_JUSTIFIED only if NVDA's net here is above zero; otherwise it drops to EXPLORATORY_CANDIDATE. "
                 "Holm across the 6 and Bonferroni across every registered trial are reported, and neither is evidence of an edge. No rule, market or threshold changes on results.")
DATA_RULE = (f"Unadjusted 1-minute bars, {START} to {END}. Only NYSE full sessions with all 390 regular-hours minutes count. The first {WARMUP_SESSIONS} scheduled full sessions are warm-up and need at least {MIN_CLEAN_WARMUP} clean. "
             f"At least {pilot.MIN_CLEAN_SHARE:.0%} of the remaining evaluation sessions must be clean, and no split may fall in the window. A market that fails is reported and not run.")


def calendar():
    days = [d.date().isoformat() for d in pd.bdate_range(START, END)]
    full = [d for d in days if d not in CLOSED and d not in EARLY_CLOSE]
    return {"scheduled": [d for d in days if d not in CLOSED], "full": full, "warmup": full[:WARMUP_SESSIONS], "evaluation": full[WARMUP_SESSIONS:]}


def calendar_problems(rows):
    """Weekdays with regular-hours bars must be exactly the scheduled sessions."""
    et = pd.to_datetime(pd.Series([r["t"] for r in rows], dtype="int64"), unit="ms", utc=True).dt.tz_convert("America/New_York")
    minutes = et.dt.hour * 60 + et.dt.minute
    traded = set(et[(minutes >= replay_engine.OPENING_MINUTE) & (minutes <= replay_engine.LAST_MINUTE)].dt.strftime("%Y-%m-%d"))
    scheduled = set(calendar()["scheduled"])
    return {"traded_on_a_closed_day": sorted(traded - scheduled), "no_bars_on_a_scheduled_day": sorted(scheduled - traded)}


def plan():
    code = {"engine": w.sha(c1.FROZEN / "engine.py"), "run": w.sha(__file__), "families": w.sha(families.__file__), "reports": w.sha(reports.__file__)}
    spec = w.sha(c1.FROZEN / "STRATEGY_SPECIFICATIONS.md")
    presets = [{"ticker": t, "setup": "C1", "config_id": f"TF-C1-EARLIER-{t}-v1", "plan_sha256": pilot.digest({"config": f"TF-C1-EARLIER-{t}-v1", "engine": code["engine"], "spec": spec, "rule": DECISION_RULE, "window": [START, END]})} for t in MARKETS]
    return {"version": "c1_earlier_window_v1", "markets": MARKETS, "presets": presets, "window": [START, END], "partition": PARTITION, "calendar": {"closed": CLOSED, "early_close": EARLY_CLOSE, **{k: len(v) for k, v in calendar().items()}},
            "protected": {"reserved_mnq_c1_window": RESERVED_MNQ_C1, "rule": "Nothing before 2024-11-04 or after 2025-03-14 is requested"}, "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "data_rule": DATA_RULE, "spec_sha256": spec, "code_sha256": code,
            "rules": "C1 unchanged: prior-session sweep and reclaim, IOC at close plus or minus 0.25 ATR, stop beyond the bar, 2R, flat 15:55. Frozen account model and sizing.",
            "cost_model": {"commission": "$0.005 per share per side", "slippage": "1 and 3 cents, the registered scenarios", "same_fill_sensitivity_bps": [2, 5], "shorts": "Assumed available with no borrow fee", "share_cap": "Whole shares up to $100,000 at the last warm-up close"},
            "routing": {"native": "None.", "external": "Massive REST minute bars for these six markets, inside this window only.", "unsupported": "Real fills, borrow, independent validation."}, "broker_execution_enabled": False, "api_spend_usd": 0}


def raw_rows(ticker):
    rows = []
    for page in sorted((DATA / "raw" / ticker).glob("page_*.json.gz")):
        rows += json.loads(gzip.decompress(page.read_bytes())).get("results") or []
    return rows


def download(provider, ticker):
    """All pages for one market, saved as received. Nothing outside the window is requested."""
    folder = DATA / "raw" / ticker
    folder.mkdir(parents=True, exist_ok=True)
    url, params, page, rows, hashes = f"{pilot.BASE_URL}/v2/aggs/ticker/{ticker}/range/1/minute/{START}/{END}", {"adjusted": "false", "sort": "asc", "limit": 50000}, 0, [], {}
    while url:
        payload = provider.get(url, params)
        target = folder / f"page_{page:03d}.json.gz"
        target.write_bytes(gzip.compress(json.dumps({k: v for k, v in payload.items() if k != "next_url"}).encode()))
        hashes[target.name] = w.sha(target)
        rows += payload.get("results") or []
        url, params, page = payload.get("next_url"), None, page + 1
    return rows, hashes


def admit(ticker, rows):
    cal = calendar()
    clean, report = pilot.admit(ticker, rows, cal["full"], cal["evaluation"])
    if clean is None:
        return None, report
    days = set(clean.session_end_date)
    report["clean_warmup_sessions"] = len(days & set(cal["warmup"]))
    report["calendar_check"] = calendar_problems(rows)
    if clean.session_end_date.min() < START or clean.session_end_date.max() > END:
        report.update(eligible=False, reason="Data outside the window")
    elif report["clean_warmup_sessions"] < MIN_CLEAN_WARMUP:
        report.update(eligible=False, reason="Too few clean warm-up sessions")
    replay_engine.MinuteData(clean)  # Refuses disorder, duplicates, bad geometry, wrong time zone.
    return clean, report


def acquire():
    if (OUT / "registration.json").exists():
        raise SystemExit("⚠️ Already registered and acquired. Nothing was repeated.")
    engine, config = c1.load_frozen()
    reproduction = c1.reproduce_mnq(engine, config)
    print(f"🔁 MNQ C1: {reproduction}", flush=True)
    if not all(v["identical"] for v in reproduction.values()):
        raise SystemExit("⚠️ MNQ-C1 did not reproduce. Nothing registered or requested.")
    p = plan()
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known:
        raise SystemExit("⚠️ Already registered. Nothing was repeated.")
    w.write(OUT / "registration.json", p)
    (OUT / "registration.sha256").write_text(w.sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        registry.register_experiment(hypothesis=HYPOTHESIS.format(ticker=row["ticker"]), strategy_id=row["config_id"], spec_sha256=p["spec_sha256"], parameters={"plan_sha256": row["plan_sha256"], "setup": "C1", "decision_rule": DECISION_RULE},
                                     instrument=row["ticker"], timeframe="5m signal, 1m execution", partition=PARTITION, status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {len(p['presets'])} before requesting any price data", flush=True)
    provider = pilot.Provider()
    admissions = {}
    for ticker in MARKETS:
        splits = [{"date": x.get("execution_date"), "from": x.get("split_from"), "to": x.get("split_to")} for x in provider.get(f"{pilot.BASE_URL}/v3/reference/splits", {"ticker": ticker, "execution_date.gte": START, "execution_date.lte": END, "limit": 10}).get("results", [])]
        dividends = [{"ex_date": x.get("ex_dividend_date"), "cash": x.get("cash_amount")} for x in provider.get(f"{pilot.BASE_URL}/v3/reference/dividends", {"ticker": ticker, "ex_dividend_date.gte": START, "ex_dividend_date.lte": END, "limit": 50}).get("results", [])]
        rows, hashes = download(provider, ticker)
        clean, report = admit(ticker, rows)
        report.update(splits_in_window=splits, dividends_in_window=dividends, raw_page_sha256=hashes)
        if splits:
            report.update(eligible=False, reason="Split in window, and bars are unadjusted")
        if clean is not None and report["eligible"]:
            warm = sorted(set(clean.session_end_date) & set(calendar()["warmup"]))[-1]
            report["last_warmup_close"] = float(clean[clean.session_end_date.eq(warm)].close.iloc[-1])
            report["share_cap"] = int(100000 // report["last_warmup_close"])
        admissions[ticker] = report
        print(f"{'✅' if report['eligible'] else '⚠️'} {ticker}: {report.get('clean_evaluation_sessions')} of {len(calendar()['evaluation'])} clean evaluation sessions, warm-up {report.get('clean_warmup_sessions')}, splits {len(splits)}, dividends {len(dividends)}, "
              f"calendar {report.get('calendar_check')}, requests {provider.requests}", flush=True)
    w.write(OUT / "admission.json", {"reference_reproduction": reproduction, "admissions": admissions, "requests": provider.requests, "created_at": datetime.now(timezone.utc).isoformat(), "provider": "Massive REST", "api_spend_usd": 0,
                                     "adjustment": "Unadjusted. Dividends not adjusted, so trades on ex-dates are reported apart", "licensing": "Owner-attested. Massive's written scope is not on file"})
    print(f"✅ Admission written. Eligible: {[t for t, a in admissions.items() if a['eligible']]}. {provider.requests} requests. No signal was computed.")
    return 0


def load_market(ticker):
    """Rebuilt from the saved pages, with their hashes checked. No request."""
    saved = w.read(OUT / "admission.json")["admissions"][ticker]
    pages = sorted((DATA / "raw" / ticker).glob("page_*.json.gz"))
    if {p.name: w.sha(p) for p in pages} != saved["raw_page_sha256"]:
        raise SystemExit(f"⚠️ {ticker} raw pages do not match the admission hashes")
    rows = raw_rows(ticker)
    clean, _ = admit(ticker, rows)
    days = sorted(clean.session_end_date.unique())
    info = {"scheduled_sessions": [d for d in calendar()["scheduled"] if days[0] <= d <= days[-1]], "evaluation_sessions": [d for d in calendar()["evaluation"] if d in set(days)], "roll_sessions": []}
    return clean, info, saved


def window_problems(trades, bars, limits, cap):
    found = [x for x in families.ledger_problems(trades, bars, limits, EQUITY["tick"], cap) if "development window" not in x]
    return found + [f"{t['session']}: outside {START} to {END}" for t in trades if not START <= t["session"] <= END]


def run():
    if (OUT / "results.json").exists():
        raise SystemExit("⚠️ Results exist. This batch runs once.")
    admission = w.read(OUT / "admission.json")
    eligible = [t for t, a in admission["admissions"].items() if a["eligible"]]
    p = w.read(OUT / "registration.json")
    engine, config = c1.load_frozen()
    prior = {c["market"]: c for c in w.read(PRIOR / "results.json")["cards"] if c["setup"] == "C1"}
    cards = []
    for ticker in eligible:
        minute, info, meta = load_market(ticker)
        engine.PRODUCTS[ticker] = {**EQUITY, "max_qty": meta["share_cap"]}
        frames = engine.features(minute)
        regimes = pilot.session_regimes(minute)
        dividends = {d["ex_date"] for d in meta["dividends_in_window"]}
        bars = {t.isoformat(): {"open": o} for t, o in zip(minute.bar_start_et, minute.open)}
        row = next(r for r in p["presets"] if r["ticker"] == ticker)
        signals = engine.signals(ticker, config, minute, frames, info)
        base_trades, base_decisions, sessions, _, account = engine.run_config(ticker, config, minute, signals, info, 1)
        stress_trades, stress_decisions, *_ = engine.run_config(ticker, config, minute, signals, info, 3)
        card = {"id": row["config_id"], "plan_sha256": row["plan_sha256"], "reused": False, **families.cell(base_trades, sessions, base_decisions, {"trades": stress_trades, "decisions": stress_decisions}, ticker, "C1", regimes, dividends, bars, EQUITY["tick"]),
                "account_status": account.status, "causality": c1.causal_sample(engine, config, ticker, minute, info, signals, limit=CAUSAL_SAMPLE), "evaluation_sessions": len(info["evaluation_sessions"])}
        before = prior[ticker]
        card["later_window"] = {"id": before["id"], "trades": before["statistics"]["trades"], "net_usd": before["statistics"]["net_usd"], "disposition": before["disposition"]}
        target = OUT / "runs" / row["config_id"]
        w.write(target / "base.json", {"trades": base_trades, "decisions": base_decisions, "sessions": sessions, "account_status": account.status})
        w.write(target / "stress_3_cents.json", {"trades": stress_trades, "decisions": stress_decisions})
        families.write_ledger(target / "trades.csv", base_trades)
        card["ledger"] = str((target / "trades.csv").relative_to(ROOT))
        card["ledger_sha256"] = w.sha(target / "trades.csv")
        w.write(target / "card.json", card)
        cards.append(card)
        s = card["statistics"]
        print(f"📊 {ticker} C1: {s['trades']} trades, net {s['net_usd']:.2f}, +2bps {card['same_fill_cost']['2']['net_usd']:.2f}, DD {s['max_drawdown_closed_usd']:.0f}, {card['disposition']}, causal {card['causality']}. Later window {before['statistics']['net_usd']:.2f}", flush=True)
    total_trials = sum(1 for e in registry.read_registry() if e["event_type"] == "experiment_registration")
    for card, adjusted in zip(cards, pilot.holm([c["statistics"]["sign_flip_p_uncorrected"] for c in cards])):
        raw = card["statistics"]["sign_flip_p_uncorrected"]
        card["holm_p_6"] = adjusted
        card["bonferroni_p_all_registered"] = None if raw is None else min(1.0, raw * total_trials)
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=card["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT", outcome={"net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"], "same_fill_2bps": card["same_fill_cost"]["2"]["net_usd"], "disposition": card["disposition"], "holm_p_6": adjusted, "ledger_sha256": card["ledger_sha256"]},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    batch = batch_verdict(cards)
    w.write(OUT / "results.json", {"cards": cards, "batch": batch, "registered_trials_including_this_batch": total_trials, "eligible_markets": eligible, "decision_rule": DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    print(f"✅ {len(cards)} run. Batch {batch}. {total_trials} registered trials in all.")
    return 0


def batch_verdict(cards):
    pooled = sum(c["statistics"]["net_usd"] for c in cards)
    pooled_2 = sum(c["same_fill_cost"]["2"]["net_usd"] for c in cards)
    positive = sum(c["statistics"]["net_usd"] > 0 for c in cards)
    verdict = "DOES_NOT_HOLD" if pooled <= 0 else "HOLDS" if positive >= 4 and pooled_2 > 0 else "MIXED"
    nvda = next((c for c in cards if c["market"] == "NVDA"), None)
    return {"verdict": verdict, "pooled_net_usd": pooled, "pooled_same_fills_plus_2_bps_usd": pooled_2, "markets_positive": positive, "markets": len(cards),
            "nvda_c1_category_after": None if nvda is None else "FURTHER_TESTING_JUSTIFIED" if nvda["statistics"]["net_usd"] > 0 else "EXPLORATORY_CANDIDATE"}


def verify():
    """Recompute every configuration and check every ledger by arithmetic. Adds no trial."""
    results = w.read(OUT / "results.json")
    engine, config = c1.load_frozen()
    problems, rows, arithmetic = [], [], 0
    for card in results["cards"]:
        ticker = card["market"]
        minute, info, meta = load_market(ticker)
        engine.PRODUCTS[ticker] = {**EQUITY, "max_qty": meta["share_cap"]}
        saved = w.read(OUT / "runs" / card["id"] / "base.json")
        bars = {t.isoformat(): {"open": o} for t, o in zip(minute.bar_start_et, minute.open)}
        found = window_problems(saved["trades"], bars, {d["signal_time"]: d["limit"] for d in saved["decisions"]}, meta["share_cap"])
        arithmetic += len(saved["trades"])
        problems += [f"{card['id']}: {x}" for x in found[:3]]
        trades, *_ = engine.run_config(ticker, config, minute, engine.signals(ticker, config, minute, engine.features(minute), info), info, 1)
        same = [t["net_pnl"] for t in trades] == [t["net_pnl"] for t in saved["trades"]]
        problems += [] if same else [f"{card['id']}: recomputed ledger differs"]
        problems += [] if card["causality"]["problems"] == 0 else [f"{card['id']}: causal check failed"]
        rows.append({"id": card["id"], "identical_on_recompute": same, "ledger_hash_matches_file": w.sha(ROOT / card["ledger"]) == card["ledger_sha256"], "causality": card["causality"]})
    problems += [] if batch_verdict(results["cards"]) == results["batch"] else ["Batch verdict does not recompute"]
    outcome = {"verification": "PASSED" if not problems else "FAILED", "problems": problems, "recomputed": len(rows), "trades_checked_by_arithmetic": arithmetic, "rows": rows, "note": "A repeat of registered configurations for verification. No new trial."}
    w.write(OUT / "verification.json", outcome)
    print({k: outcome[k] for k in ("verification", "recomputed", "trades_checked_by_arithmetic")}, problems[:8])
    return 0 if not problems else 1


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ("plan", "acquire", "run", "verify"):
        group.add_argument(f"--{name}", action="store_true")
    args = parser.parse_args()
    if args.plan:
        p = plan()
        print(f"🎯 {[x['config_id'] for x in p['presets']]} on {START} to {END}. Calendar {p['calendar']}. Nothing registered.")
        return 0
    return acquire() if args.acquire else run() if args.run else verify()


if __name__ == "__main__":
    raise SystemExit(main())
