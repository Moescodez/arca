#!/usr/bin/env python3
"""Bounded cross-market pilot: the registered 5-minute preset family on stocks and ETFs.

Twelve configurations, fixed here before any price data is downloaded. Registers first,
then acquires only those instruments, then runs on `replay_resting_limit_v2`. The window
is the same development dates as the futures, and nothing after 2026-01-02 is requested,
because later dates are reserved. No TradingView or broker access. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_pilot.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_pilot.py --acquire
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_cross_market_pilot.py --run
"""
from __future__ import annotations

import argparse
import glob
import gzip
import hashlib
import json
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/cross_market_pilot_v1"
DATA = ROOT / "data/equity_pilot_v1"
PARTITION = "pilot_development_20250317_20260102"
START, END = "2025-03-17", "2026-01-02"
WARMUP_SESSIONS = 20
BASE_URL = "https://api.massive.com"
REQUEST_SPACING_SECONDS = 13
MIN_CLEAN_SHARE = .90

# Chosen before any outcome exists. A broad ETF, a sector ETF, one volatile stock, one stock outside technology.
PRIMARY = {"SPY": "ETF, broad market", "SMH": "ETF, semiconductors", "NVDA": "Stock, high volatility, semiconductors", "JPM": "Stock, financials"}
# Used only if a primary fails the data rule. Set now, so the swap cannot be chosen from results.
ALTERNATE = {"SPY": "IWM", "SMH": "QQQ", "NVDA": "AMD", "JPM": "XOM"}
OTHER_CANDIDATES = ["AMD", "AVGO", "MU", "TSM", "TSLA", "PLTR", "XOM", "QQQ", "IWM", "SOXL", "SOXS", "XLF", "XLE", "XLV"]
FAMILIES = ("OR_RETEST", "TREND_PULLBACK", "STRUCTURE_RECLAIM")
TF, EXIT = 5, "2R"
EQUITY_PRODUCT = {"tick": .01, "point": 1., "fee": .01, "max_qty": 10 ** 6}  # $0.005 a share a side
NOTIONAL_CAP_USD = 100000.
SAME_FILL_BPS = (5, 10)  # The frozen equity research friction levels, kept as sensitivities here.
HYPOTHESIS = ("The registered higher-timeframe preset family behaves differently by market structure: on {ticker}, {family} on 5-minute entries "
              "with a 1-hour trend and 15-minute structure has positive net after costs under resting-limit execution. No rule is changed for this market.")
DECISION_RULE = ("INVESTIGATE_ONLY needs net above zero, at least 30 trades, net above zero on the same fills with 10 bps more per side, at least 3 active months, "
                 "and net above zero without the best trade. Under 30 trades is INSUFFICIENT_SAMPLE whatever the P&L. Otherwise NOT_PURSUED. Holm-adjusted p values are reported across all 12. "
                 "Nothing here is validation, and no parameter is tuned on this result.")
COST_MODEL = {"commission": "$0.005 per share per side. The frozen spec's $1 per order minimum is reported separately",
              "slippage": "1 cent per side on marketable entries, capped at the limit, and on stops and forced flats. None on limit fills",
              "sensitivity": "Same fills plus 5 and 10 bps per side, the frozen equity friction levels",
              "shorts": "Assumed available with no borrow fee. Unverified, so long and short are reported apart"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preset(ticker, family):
    return {"id": f"TF-PILOT-{ticker}-{family}-{TF}-{EXIT}-resting-v2", "family": family, "tf": TF, "exit": EXIT, "reward_risk": 2, "htf": True}


def plan():
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    code = {"run": w.sha(__file__), "resting": w.sha(resting.__file__), "engine": w.sha(engine.__file__), "reports": w.sha(reports.__file__)}
    return {"version": "cross_market_pilot_v1", "execution_model": resting.RestingLimitV2Engine.model, "window": [START, END], "partition": PARTITION, "instruments": PRIMARY, "alternates": ALTERNATE,
            "data_rule": f"Unadjusted 1-minute bars. Only sessions with all 390 regular-hours minutes count. At least {MIN_CLEAN_SHARE:.0%} of evaluation sessions must be clean, and no split may fall in the window. Otherwise the alternate is used.",
            "families": FAMILIES, "timeframe": TF, "exit": EXIT, "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "cost_model": COST_MODEL, "product": EQUITY_PRODUCT, "notional_cap_usd": NOTIONAL_CAP_USD,
            "spec_sha256": spec, "code_sha256": code, "routing": {"native": "None. Claude's TradingView grant is read-only.", "external": "Massive REST minute bars for these instruments only, inside the development window.",
                                                                 "unsupported": "Real fills, borrow availability, tick-level sequence, independent validation."},
            "presets": [{"ticker": t, "config": preset(t, f), "plan_sha256": digest({"ticker": t, "family": f, "spec": spec, "model": resting.RestingLimitV2Engine.model, "window": [START, END]})} for t in PRIMARY for f in FAMILIES],
            "broker_execution_enabled": False, "api_spend_usd": 0}


def register_row(row, spec, now):
    registry.register_experiment(hypothesis=HYPOTHESIS.format(ticker=row["ticker"], family=row["config"]["family"]), strategy_id=row["config"]["id"], spec_sha256=spec,
                                 parameters={"plan_sha256": row["plan_sha256"], "config": row["config"], "decision_rule": DECISION_RULE, "execution_model": resting.RestingLimitV2Engine.model},
                                 instrument=row["ticker"], timeframe="5m entry, 15m structure, 1h trend", partition=PARTITION, status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))


def register(p):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known or (OUT / "registration.json").exists():
        raise SystemExit(f"⚠️ Already registered. See {OUT}. Nothing was repeated.")
    w.write(OUT / "registration.json", p)
    (OUT / "registration.sha256").write_text(w.sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        register_row(row, p["spec_sha256"], now)


class Provider:
    """Bearer header, one host, one request per spacing interval. The key never enters a URL, a message or a file."""

    def __init__(self):
        import requests
        from dotenv import dotenv_values
        key = (dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY") or "").strip()
        if not key:
            raise SystemExit("⚠️ MASSIVE_API_KEY is not set.")
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + key
        self.last = 0.0
        self.requests = 0

    def get(self, url, params=None):
        if urlparse(url).hostname != "api.massive.com":
            raise ValueError("Refusing a non-Massive URL")
        wait = REQUEST_SPACING_SECONDS - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        response = self.session.get(url, params=params, timeout=60)
        self.last = time.monotonic()
        self.requests += 1
        if response.status_code != 200:
            raise RuntimeError(f"Provider returned {response.status_code} for {urlparse(url).path}")
        return response.json()


def splits_in_window(provider, ticker):
    payload = provider.get(f"{BASE_URL}/v3/reference/splits", {"ticker": ticker, "execution_date.gte": START, "execution_date.lte": END, "limit": 10})
    return [{"date": x.get("execution_date"), "from": x.get("split_from"), "to": x.get("split_to")} for x in payload.get("results", [])]


def download(provider, ticker):
    """All pages for one instrument, saved as received. Nothing past END is requested."""
    folder = DATA / "raw" / ticker
    folder.mkdir(parents=True, exist_ok=True)
    url, params, page, rows, hashes = f"{BASE_URL}/v2/aggs/ticker/{ticker}/range/1/minute/{START}/{END}", {"adjusted": "false", "sort": "asc", "limit": 50000}, 0, [], {}
    while url:
        payload = provider.get(url, params)
        target = folder / f"page_{page:03d}.json.gz"
        safe = {k: v for k, v in payload.items() if k != "next_url"}
        target.write_bytes(gzip.compress(json.dumps(safe).encode()))
        hashes[target.name] = w.sha(target)
        rows += payload.get("results") or []
        url, params, page = payload.get("next_url"), None, page + 1
    return rows, hashes


def admit(ticker, rows, admitted_days, evaluation_days):
    """Keep regular-hours minutes of sessions with all 390 present. Never fills or repairs."""
    frame = pd.DataFrame(rows)
    if frame.empty:
        return None, {"ticker": ticker, "clean_evaluation_sessions": 0, "eligible": False, "reason": "No data"}
    utc = pd.to_datetime(frame.t, unit="ms", utc=True)
    if (frame.t % 60000 != 0).any() or utc.duplicated().any() or not utc.is_monotonic_increasing:
        return None, {"ticker": ticker, "clean_evaluation_sessions": 0, "eligible": False, "reason": "Timestamps fail minute or order checks"}
    et = utc.dt.tz_convert("America/New_York")
    minutes = et.dt.hour * 60 + et.dt.minute
    day = et.dt.strftime("%Y-%m-%d")
    keep = (minutes >= engine.OPENING_MINUTE) & (minutes <= engine.LAST_MINUTE) & day.isin(admitted_days)
    clean = pd.DataFrame({"open": frame.o, "high": frame.h, "low": frame.l, "close": frame.c, "volume": frame.v, "session_end_date": day, "selected_contract": ticker, "roll_event": False,
                          "bar_start_utc": utc, "bar_start_et": et, "instrument": ticker})[keep].reset_index(drop=True)
    counts = clean.groupby("session_end_date").size()
    full = counts[counts == 390].index
    clean = clean[clean.session_end_date.isin(full)].reset_index(drop=True)
    clean_eval = sorted(set(full) & set(evaluation_days))
    off_grid = int(((clean[["open", "high", "low", "close"]] * 100).round(6) % 1 != 0).any(axis=1).sum())
    report = {"ticker": ticker, "raw_rows": len(rows), "regular_minutes_kept": len(clean), "sessions_all_390": len(full), "clean_evaluation_sessions": len(clean_eval), "evaluation_sessions_possible": len(evaluation_days),
              "clean_share": len(clean_eval) / len(evaluation_days), "short_sessions_excluded": sorted(set(counts.index) - set(full)), "minutes_with_sub_penny_prices": off_grid, "first_session": clean.session_end_date.iloc[0] if len(clean) else None,
              "last_session": clean.session_end_date.iloc[-1] if len(clean) else None, "eligible": len(clean_eval) / len(evaluation_days) >= MIN_CLEAN_SHARE}
    return clean, report


def liquidity_from_saved_daily():
    """Median daily dollar volume, from daily files already on disk. Prices here decide no strategy."""
    wanted = set(PRIMARY) | set(ALTERNATE.values()) | set(OTHER_CANDIDATES)
    seen = {t: [] for t in wanted}
    files = sorted(glob.glob(str(ROOT / "data/equity_orb15/massive/raw/grouped_daily/*.json.gz")))
    for path in files:
        for row in json.loads(gzip.open(path).read()).get("results", []):
            if row.get("T") in wanted:
                seen[row["T"]].append(row["v"] * row.get("vw", row["c"]))
    return {t: {"median_dollar_volume_usd": statistics.median(v) if v else None, "days": len(v)} for t, v in seen.items()}, len(files)


def acquire(p):
    if not (OUT / "registration.json").exists():
        register(p)
        print(f"✅ Registered {len(p['presets'])} before downloading any price data")
    info = w.binding()  # The same admitted futures calendar, so the windows match.
    days, evaluation = list(info["admitted_sessions"]), list(info["evaluation_sessions"])
    provider = Provider()
    selected, admissions, swaps = {}, {}, []
    liquidity, daily_files = liquidity_from_saved_daily()
    for ticker in PRIMARY:
        for candidate, role in ((ticker, "primary"), (ALTERNATE[ticker], "alternate")):
            splits = splits_in_window(provider, candidate)
            rows, hashes = download(provider, candidate)
            clean, report = admit(candidate, rows, days, evaluation)
            report.update(splits_in_window=splits, role=role, raw_page_sha256=hashes)
            if splits:
                report.update(eligible=False, reason="Split in window, and bars are unadjusted")
            admissions[candidate] = report
            print(f"{'✅' if report['eligible'] else '⚠️'} {candidate}: {report.get('clean_evaluation_sessions')} of {len(evaluation)} clean evaluation sessions, splits {len(splits)}, requests so far {provider.requests}", flush=True)
            if report["eligible"]:
                snapshot = DATA / f"{candidate}.pkl.gz"
                clean.to_pickle(snapshot)
                report["snapshot"] = str(snapshot.relative_to(ROOT))
                report["snapshot_sha256"] = w.sha(snapshot)
                selected[ticker] = candidate
                if role == "alternate":
                    swaps.append({"primary": ticker, "alternate": candidate})
                break
    probes = {}
    for ticker in OTHER_CANDIDATES:
        if ticker in admissions:
            continue
        payload = provider.get(f"{BASE_URL}/v2/aggs/ticker/{ticker}/range/1/minute/2025-04-14/2025-04-14", {"adjusted": "false", "limit": 400, "sort": "asc"})
        rows = payload.get("results") or []
        et = pd.to_datetime(pd.Series([r["t"] for r in rows], dtype="int64"), unit="ms", utc=True).dt.tz_convert("America/New_York")
        regular = int((((et.dt.hour * 60 + et.dt.minute) >= engine.OPENING_MINUTE) & ((et.dt.hour * 60 + et.dt.minute) <= engine.LAST_MINUTE)).sum()) if len(rows) else 0
        probes[ticker] = {"bars_returned_on_probe_day": len(rows), "regular_minutes_on_probe_day": regular, "splits_in_window": splits_in_window(provider, ticker), "probe_day": "2025-04-14"}
        print(f"🔎 {ticker}: {regular} of 390 regular minutes on the probe day, splits {len(probes[ticker]['splits_in_window'])}", flush=True)
    w.write(OUT / "admission.json", {"selected": selected, "swaps": swaps, "admissions": admissions, "probes": probes, "liquidity": liquidity, "daily_files_used": daily_files, "requests": provider.requests,
                                     "adjustment": "Unadjusted, no split in any selected instrument's window. Dividends are not adjusted", "created_at": datetime.now(timezone.utc).isoformat(), "provider": "Massive REST", "api_spend_usd": 0})
    print(f"✅ Acquired {selected}. Swaps {swaps}. {provider.requests} requests. No signal was computed.")
    if swaps:
        now = datetime.now(timezone.utc).isoformat()
        for swap in swaps:
            for family in FAMILIES:
                row = {"ticker": swap["alternate"], "config": preset(swap["alternate"], family), "plan_sha256": digest({"ticker": swap["alternate"], "family": family, "spec": p["spec_sha256"], "model": resting.RestingLimitV2Engine.model, "window": [START, END]})}
                register_row(row, p["spec_sha256"], now)
    return 0


class EquitySizing:
    """Whole shares, capped by notional. Limits sit on the penny grid, moved against the trade if a bar printed sub-penny."""

    def _decide(self, signal, m):
        signal = dict(signal)
        signal["limit"] = execution.tickround(signal["limit"], self.tick, signal["direction"])
        self.max_qty = int(NOTIONAL_CAP_USD // signal["limit"])
        super()._decide(signal, m)


def equity(cls):
    return type("Equity" + cls.__name__, (EquitySizing, cls), {})


def session_regimes(frame):
    """Regime known before each session opens: prior volatility against its 20-day median, and prior 20-day direction."""
    daily = frame.groupby("session_end_date", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    daily["range"] = (daily.high - daily.low) / daily.close
    prior = daily["range"].shift(1)
    vol = np.where(prior >= prior.rolling(20).median(), "high_volatility", "low_volatility")
    direction = daily.close.shift(1) - daily.close.shift(21)
    labels = {}
    for i, day in enumerate(daily.index):
        if np.isnan(prior.iloc[i]) or np.isnan(direction.iloc[i]) or np.isnan(prior.rolling(20).median().iloc[i]):
            labels[day] = "unclassified"
        else:
            labels[day] = f"{vol[i]}_{'uptrend' if direction.iloc[i] > 0 else 'downtrend'}"
    return labels


def by_regime(trades, regimes):
    out = {}
    for t in trades:
        row = out.setdefault(regimes.get(t["session"], "unclassified"), {"trades": 0, "net_usd": 0.0})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
    return out


def by_entry_hour(trades):
    out = {}
    for t in trades:
        row = out.setdefault(t["entry_time"][11:13] + ":00", {"trades": 0, "net_usd": 0.0})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
    return dict(sorted(out.items()))


def classify(stats, same_10, months_active):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if stats["net_usd"] > 0 and same_10["net_usd"] > 0 and months_active >= 3 and stats["net_without_best_trade_usd"] > 0:
        return "INVESTIGATE_ONLY"
    return "NOT_PURSUED"


def trade_context(ticker_engine):
    """What the rules saw for each trade: the check at the signal bar, the sources it used, and the fill."""
    events = ticker_engine.events
    rows = []
    for t in ticker_engine.trades:
        check = next((e for e in events if e["type"] == "RULE_EVAL" and e["bar_end"] == t["signal_time"]), None)
        rows.append({"session": t["session"], "direction": t["direction"], "signal_time": t["signal_time"], "entry_time": t["entry_time"], "exit_time": t["exit_time"], "entry": t["entry"], "stop": t["initial_stop"], "target": t["target"], "exit": t["exit"],
                     "exit_reason": t["exit_reason"], "quantity": t["quantity"], "net_pnl": t["net_pnl"], "net_r": t["net_r"], "fill_kind": t.get("fill_kind"), "minutes_in_trade": reports.time_in_trade_minutes(t), "mfe_points": t["mfe_lower_points"], "mae_points": t["mae_lower_points"],
                     "best_available_points": t["session_available_mfe_points"], "uncertainty": [u["code"] for u in t["uncertainty"]],
                     "rule": None if check is None else {"checks": check["checks"], "hour_source_end": check["hour_source_end"], "hour_trend": check["hour_trend"], "structure_source_end": check["structure_source_end"], "support": check["support"], "resistance": check["resistance"]}})
    return rows


def holm(pvalues):
    known = [(p, i) for i, p in enumerate(pvalues) if p is not None]
    adjusted = [None] * len(pvalues)
    running = 0.0
    for rank, (p, i) in enumerate(sorted(known)):
        running = max(running, min(1.0, p * (len(known) - rank)))
        adjusted[i] = running
    return adjusted


def run():
    admission = w.read(OUT / "admission.json")
    registration = w.read(OUT / "registration.json")
    if w.sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip():
        raise SystemExit("⚠️ Registration changed")
    if (OUT / "results.json").exists():
        raise SystemExit("⚠️ Results exist. A completed plan is not repeated.")
    registered = {r.get("strategy_id"): r for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    window = {}
    cards = []
    v2 = resting.RestingLimitV2Engine
    for primary, ticker in admission["selected"].items():
        meta = admission["admissions"][ticker]
        if w.sha(ROOT / meta["snapshot"]) != meta["snapshot_sha256"]:
            raise SystemExit("⚠️ Snapshot hash changed: " + ticker)
        frame = pd.read_pickle(ROOT / meta["snapshot"])
        data = engine.MinuteData(frame)
        days = sorted(frame.session_end_date.unique())
        info = {"evaluation_sessions": days[WARMUP_SESSIONS:], "warmup_sessions": days[:WARMUP_SESSIONS], "roll_sessions": []}
        window[ticker] = {"first_evaluation": days[WARMUP_SESSIONS], "last": days[-1], "evaluation_sessions": len(info["evaluation_sessions"])}
        execution.PRODUCTS[ticker] = EQUITY_PRODUCT
        regimes = session_regimes(frame)
        for family in FAMILIES:
            config = preset(ticker, family)
            if config["id"] not in registered:
                raise SystemExit("⚠️ Not registered: " + config["id"])
            runs = resting.run_ladder(data, config, info, product=ticker, wrap=equity, active=v2)
            retained = equity(v2)(data, config, info, product=ticker, retain_events=True).run()
            base = runs["resting_1_tick"]
            if retained.chain != base.chain:
                raise SystemExit("⚠️ Retaining events changed the chain")
            stats = reports.trade_statistics(base.trades, base.sessions)
            same = {str(b): reports.same_fill_bps(base.trades, b, 1.) for b in SAME_FILL_BPS}
            months = {}
            for t in base.trades:
                months[t["session"][:7]] = months.get(t["session"][:7], 0.0) + t["net_pnl"]
            minimum_fee_extra = sum(max(0.0, 2.0 - t["fees"]) for t in base.trades)
            card = {"id": config["id"], "instrument": ticker, "description": PRIMARY.get(ticker, "Alternate for " + primary), "family": family, "tf": TF, "exit": EXIT, "execution_model": v2.model, "window": window[ticker], "signals": len(base.decisions), "statistics": stats,
                    "same_fill_cost": same, "commission_minimum_extra_usd": minimum_fee_extra, "fill_rules": {n: {k: v for k, v in reports.eligibility_row(n, r.trades, r.decisions).items() if k != "fills_on_sessions"} for n, r in runs.items()},
                    "gap_risk": reports.gap_risk(base.trades), "gap_risk_market_entry": reports.gap_risk(runs["market_entry_1_tick"].trades), "by_regime": by_regime(base.trades, regimes), "by_entry_hour": by_entry_hour(base.trades), "monthly_net_usd": months,
                    "active_months": len(months), "decision_dispositions": dict(Counter(str(d["disposition"]) for d in base.decisions)), "account_status": base.account.status, "uncertainty_flags": sum(len(t["uncertainty"]) for t in base.trades), "evidence_chain": base.chain,
                    "disposition": classify(stats, same["10"], len(months))}
            cards.append(card)
            target = OUT / "runs" / config["id"]
            w.write(target / "base.json", base.result())
            w.write(target / "trade_context.json", trade_context(retained))
            w.write(target / "card.json", card)
            print(f"📊 {config['id']}: {stats['trades']} trades, net {stats['net_usd']:.2f}, +10bps {same['10']['net_usd']:.2f}, PF {stats['profit_factor']}, {card['disposition']}", flush=True)
    for card, adjusted in zip(cards, holm([c["statistics"]["sign_flip_p_uncorrected"] for c in cards])):
        card["holm_p"] = adjusted
    for card in cards:
        plan_sha = digest({"ticker": card["instrument"], "family": card["family"], "spec": registration["spec_sha256"], "model": v2.model, "window": [START, END]})
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=plan_sha, status="EXPLORATORY_DEVELOPMENT_RESULT",
                                           outcome={"net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"], "same_fill_10bps": card["same_fill_cost"]["10"]["net_usd"], "disposition": card["disposition"], "holm_p": card["holm_p"], "card_sha256": w.sha(OUT / "runs" / card["id"] / "card.json")},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    w.write(OUT / "results.json", {"cards": cards, "window": window, "decision_rule": DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(), "classification": ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]})
    print(f"✅ {len(cards)} configurations complete")
    return 0


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", action="store_true")
    group.add_argument("--acquire", action="store_true")
    group.add_argument("--run", action="store_true")
    args = parser.parse_args()
    p = plan()
    if args.plan:
        print(f"🎯 {len(p['presets'])} configurations, nothing registered: {[x['config']['id'] for x in p['presets']]}")
        print(f"   Window {START} to {END}. Model {p['execution_model']}.")
        return 0
    if args.acquire:
        return acquire(p)
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
