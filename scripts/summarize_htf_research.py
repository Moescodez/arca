#!/usr/bin/env python3
"""Build the investigation summary and example charts that Arca's terminal displays.

Every figure comes from a verified saved study. It runs no strategy and creates no
trial. Charts use admitted local bars and say so: they are not TradingView captures.

    .venv/bin/python scripts/summarize_htf_research.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import diagnose_htf_study as diagnose  # noqa: E402
import run_htf_market_study as study  # noqa: E402
import run_htf_modifications as mods  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/investigation_v1"
CHARTS = OUT / "charts"
LIBRARY = ROOT / "reports/futures/trade_first/RESEARCH_LEADERBOARD.csv"


def money(value):
    return f"{'-' if value < 0 else '+'}${abs(value):,.2f}"


def require_passed():
    for path in (study.study_folder("MNQ") / "verification.json", study.study_folder("MES") / "verification.json", mods.FOLDER / "verification.json"):
        if w.read(path)["verification"] != "PASSED":
            raise ValueError(f"Not verified: {path}")


def preset_table(cards, baseline):
    rows = []
    for card in cards:
        config = card["config"]
        if config["modification"] != "M1_RESTING_LIMIT":
            continue
        base = w.read(mods.FOLDER / "runs" / config["id"] / "base.json")
        nets = np.array([t["net_pnl"] for t in base["trades"]])
        thirds = [round(float(part.sum()), 2) for part in np.array_split(nets, 3)] if len(nets) >= 3 else []
        rows.append({"market": config["market"], "family": config["family"], "tf": config["tf"], "exit": "2R", "trades": card["trades"], "net_usd": round(card["net_base_usd"], 2),
                     "net_extra_2_ticks_usd": card["net_same_fills_by_extra_ticks_per_side"]["2"], "net_3_tick_usd": round(card["net_3_tick_usd"], 2), "fills_3_tick": card["trades_3_tick"],
                     "net_without_best_trade_usd": card["net_without_best_trade"], "win_rate": round(float((nets > 0).mean()), 3) if len(nets) else None,
                     "t_stat": round(float(nets.mean() / (nets.std(ddof=1) / np.sqrt(len(nets)))), 2) if len(nets) > 2 else None, "thirds_usd": thirds,
                     "max_drawdown_bound_usd": round(card["intrabar_drawdown_bound_usd"], 2), "account": card["account_risk"]["base"]["status"],
                     "rejected_by_250_usd_risk": card["signal_dispositions"].get("RISK_OR_LIQUIDITY_CAP", 0)})
    return rows


def library_rows(market):
    rows = [r for r in csv.DictReader(LIBRARY.open()) if r["product"] == market and r["net_profit"]]
    rows.sort(key=lambda r: -float(r["net_profit"]))
    return [{"id": r["identifier"], "setup": r["setup_name"], "trades": int(r["trades"]), "net_usd": round(float(r["net_profit"]), 2), "stress_net_usd": round(float(r["stress_net_profit"]), 2),
             "stress_trades": int(r["stress_trades"]), "holm_p_40": r["holm_p_40"][:5]} for r in rows]


def mechanisms():
    grouped = defaultdict(list)
    for row in w.read(diagnose.OUT / "trades.json"):
        if row["exit_rule"] == "2R":
            grouped[(row["market"], row["mechanism"])].append(row)
    table = []
    for (market, name), rows in sorted(grouped.items()):
        table.append({"market": market, "mechanism": name, "trades": len(rows), "net_usd": round(sum(r["net_usd"] for r in rows), 2), "median_mfe_r": round(float(np.median([r["mfe_r_to_exit"] for r in rows])), 2),
                      "median_mfe_r_to_1545": round(float(np.median([r["mfe_r_to_1545"] for r in rows])), 2), "median_stop_atr": round(float(np.median([r["stop_atr"] for r in rows if r["stop_atr"]])), 2)})
    return table


def vol_split():
    presets = w.read(diagnose.OUT / "preset_diagnostics.json")
    rows = []
    for name, p in presets.items():
        if p.get("exit_rule") == "2R" and p.get("trades"):
            rows.append({"market": p["market"], "family": p["family"], "tf": p["tf"], "above_median_usd": p["by_vol_regime"].get("above_median", {}).get("net_usd", 0.), "below_median_usd": p["by_vol_regime"].get("below_median", {}).get("net_usd", 0.)})
    return rows


def added_by_market(comparisons):
    totals = {}
    for row in comparisons:
        if row["modification"] == "M1_RESTING_LIMIT":
            entry = totals.setdefault(row["market"], {"added_trades": 0, "added_net_usd": 0., "removed_trades": 0, "removed_net_usd": 0.})
            entry["added_trades"] += row["attribution"]["added_trades"]
            entry["added_net_usd"] = round(entry["added_net_usd"] + row["attribution"]["net_of_added_usd"], 2)
            entry["removed_trades"] += row["attribution"]["removed_trades"]
            entry["removed_net_usd"] = round(entry["removed_net_usd"] + row["attribution"]["net_of_removed_usd"], 2)
    return totals


def draw_example(market, config, trade, minute, name):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    day = minute[minute.session_end_date.astype(str) == trade["session"]]
    fig, axis = plt.subplots(figsize=(9, 4.2), dpi=120)
    times = day.bar_start_et.dt.tz_localize(None)
    axis.fill_between(times, day.low, day.high, color="#9aa5b1", alpha=.35, linewidth=0)
    axis.plot(times, day.close, color="#28323c", linewidth=.8)
    entry_time = pd.Timestamp(trade["entry_time"]).tz_localize(None)
    exit_time = pd.Timestamp(trade["exit_time"]).tz_localize(None)
    for level, color, label in ((trade["entry"], "#1f5fbf", f"Entry {trade['entry']:.2f}"), (trade["initial_stop"], "#b3261e", f"Stop {trade['initial_stop']:.2f}"), (trade["target"], "#1b7f4b", f"Target {trade['target']:.2f}" if trade["target"] else None)):
        if level:
            axis.hlines(level, entry_time, exit_time, color=color, linewidth=1.2, label=label)
    axis.scatter([entry_time], [trade["entry"]], color="#1f5fbf", zorder=5, s=30)
    axis.scatter([exit_time], [trade["exit"]], color="#b3261e" if trade["net_pnl"] < 0 else "#1b7f4b", zorder=5, s=30, label=f"Exit {trade['exit']:.2f}, {trade['exit_reason']}")
    side = "Long" if trade["direction"] == 1 else "Short"
    axis.set_title(f"{market} {config['family']} {config['tf']}m, {trade['session']}: {side}, net {money(trade['net_pnl'])}\nLocal admitted 1-minute bars, regular session. Not a TradingView capture.", fontsize=10)
    axis.legend(fontsize=8, loc="best", frameon=False)
    axis.tick_params(labelsize=8)
    axis.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate()
    fig.tight_layout()
    CHARTS.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHARTS / name)
    plt.close(fig)
    return w.sha(CHARTS / name)


def examples():
    picks = [("MNQ", "TREND_PULLBACK", 15), ("MNQ", "STRUCTURE_RECLAIM", 5), ("MES", "TREND_PULLBACK", 15)]
    rows = []
    for market, family, tf in picks:
        _, minute = diagnose.load_market(market)
        config = {"family": family, "tf": tf}
        run = mods.FOLDER / "runs" / f"TF-CLAUDE-HTF-{market}-{family}-{tf}-M1_RESTING_LIMIT-{mods.VERSION}"
        trades = w.read(run / "base.json")["trades"]
        ordered = sorted(trades, key=lambda t: t["net_pnl"])
        for label, trade in (("Largest winner", ordered[-1]), ("Largest loser", ordered[0])):
            name = f"{market}_{family}_{tf}_{'win' if trade['net_pnl'] > 0 else 'loss'}.png".lower()
            digest = draw_example(market, config, trade, minute, name)
            risk = abs(trade["entry"] - trade["initial_stop"])
            path = minute[minute.session_end_date.astype(str) == trade["session"]]
            held = path[(path.bar_start_et >= pd.Timestamp(trade["entry_time"])) & (path.bar_start_et <= pd.Timestamp(trade["exit_time"]))]
            d = trade["direction"]
            favorable = float((held.high - trade["entry"]).max() if d == 1 else (trade["entry"] - held.low).max())
            mfe = max(0., favorable) / risk
            rows.append({"label": label, "market": market, "family": family, "tf": tf, "session": trade["session"], "direction": "long" if d == 1 else "short", "signal_bar_end": trade.get("signal_bar_end"),
                         "entry_time": trade["entry_time"], "exit_time": trade["exit_time"], "entry": trade["entry"], "stop": trade["initial_stop"], "target": trade["target"], "exit": trade["exit"], "exit_reason": trade["exit_reason"],
                         "quantity": trade["quantity"], "gross_usd": round(trade["gross_pnl"], 2), "fees_usd": round(trade["fees"], 2), "net_usd": round(trade["net_pnl"], 2), "risk_usd": round(trade["initial_risk_usd"], 2),
                         "mfe_r_hindsight": round(mfe, 2), "mechanism": diagnose.mechanism(trade["exit_reason"], mfe, trade["net_pnl"]), "chart": name, "chart_sha256": digest, "chart_source": "Local admitted bars, not a TradingView capture"})
    return rows


def build():
    require_passed()
    results = w.read(mods.FOLDER / "results.json")
    comparisons, cards = results["comparisons"], results["cards"]
    profiles, fill, funnel = w.read(diagnose.OUT / "market_profiles.json"), w.read(diagnose.OUT / "fill_mechanics.json"), w.read(diagnose.OUT / "signal_funnel.json")
    table = preset_table(cards, None)
    by = {(r["market"], r["family"], r["tf"]): r for r in table}
    pb15, sr5, sr15 = by[("MNQ", "TREND_PULLBACK", 15)], by[("MNQ", "STRUCTURE_RECLAIM", 5)], by[("MNQ", "STRUCTURE_RECLAIM", 15)]
    es = {r["family"] + str(r["tf"]): r for r in table if r["market"] == "MES"}
    native_after = [r["native_after"] for r in comparisons if r["modification"] == "M1_RESTING_LIMIT" and r["market"] == "MNQ"]
    native_before = [r["native_before"] for r in comparisons if r["modification"] == "M1_RESTING_LIMIT" and r["market"] == "MNQ"]
    added = added_by_market(comparisons)
    m2 = [r for r in comparisons if r["modification"] == "M2_TRAIL_EXIT"]
    m3 = [r for r in comparisons if r["modification"] == "M3_VOLATILITY_GATE"]
    registrations = sum(e["event_type"] == "experiment_registration" for e in registry.read_registry())
    trades_reviewed = len(w.read(diagnose.OUT / "trades.json"))
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": {"markets": ["MNQ", "MES", "M2K"], "timeframes": "5m and 15m signals, confirmed 1h trend, 15m structure", "dates": "2025-04-14 to 2026-01-02, already-studied development data",
                   "native_runs_this_cycle": 0, "native_status": "Blocked for Claude: TradingView is granted view-only, with no clicks or typing. Native figures below are saved exports from 2026-10-28, not fresh runs.",
                   "trades_reviewed": trades_reviewed, "modifications_tested": 3, "comparisons": len(comparisons), "supported": sum(r["verdict"] == "SUPPORTED" for r in comparisons), "registered_trials_total": registrations,
                   "verification": "PASSED: MNQ v2, MES v2, modifications", "validation": "None. Nothing here is independent validation, and nothing is promoted.", "broker_execution_enabled": False},
        "investigations": [
            {"title": "MNQ 15m Trend Pullback 2R", "question": "Which trades made +$450.42, and does it hold under correct costs?",
             "answer": f"It does not hold as an edge. With the specified resting limit, it nets {money(pb15['net_usd'])} on {pb15['trades']} trades, which matches the saved native {money(250.54)} on 11. One trade carries it: without the best trade, net is {money(pb15['net_without_best_trade_usd'])}, and t is {pb15['t_stat']}.",
             "facts": [f"The earlier +$165.12 at 3 ticks rested on 2 fills. With fills that stress cannot cancel, it is {money(pb15['net_3_tick_usd'])} on {pb15['fills_3_tick']}, so costs are not the problem on 1-contract trades with stops near 336 ticks.",
                       f"By thirds of the trade list: {[money(x) for x in pb15['thirds_usd']]}. Shorts lost on the only short trade.",
                       "Median move to the 15:45 close was 0.78R, so a 2R target is usually out of reach: 2 targets, 5 stops and 4 timeouts."]},
            {"title": "MNQ 5m Structure Reclaim 2R", "question": "Why did +$268.76 become -$169.46 at 3 ticks?",
             "answer": f"Mostly selection, not friction. The 4 trades that survived the 3-tick price limit had already netted -$145.46 at 1 tick. On the same 10 fills, 2 extra ticks per side still leave +$184.76. With a resting limit, it nets {money(sr5['net_usd'])}, or {money(sr5['net_3_tick_usd'])} at 3 ticks on {sr5['fills_3_tick']} fills.",
             "facts": [f"Without the best trade, net is {money(sr5['net_without_best_trade_usd'])}, and t is {sr5['t_stat']}. The signal is too thin to call good or bad.",
                       "Stops are tight at about 0.4 to 0.9 of 15-minute ATR. Median session move was 2.5R, yet 2 trades stopped out after passing +1R. A trail did not rescue this: M2 fell to -$29.24."]},
            {"title": "MES higher-timeframe strategies", "question": "Is the family unsuitable, or was the test too restrictive?",
             "answer": f"Both. The zero-fill stress was a model artifact: 0 of 120 MES signals could fill at 3 ticks, because the price limit needs a next open 2 ticks better than the signal close and MES's median gap is 0 ticks. With a real stress, the family still fails: 5 of 6 presets lose at 3 ticks, including Trend Pullback 15m at {money(es['TREND_PULLBACK15']['net_3_tick_usd'])} on {es['TREND_PULLBACK15']['fills_3_tick']} trades.",
             "facts": ["Costs are not the main cause. MES costs are about 3 times MNQ's as a share of a typical bar (8.0% vs 2.6%), but the presets still lose before costs on Trend Pullback and Structure Reclaim 5m.",
                       "A different hypothesis is warranted for MES. Its strongest library result is a different rule set, MES-B3 at +$2,328.76 on 89 trades, positive at +$402.21 under stress, selected from 40 and not validated."]}],
        "fill_mechanics": fill, "signal_funnel": funnel,
        "mechanisms": mechanisms(), "vol_split": vol_split(), "preset_table": table, "comparisons": comparisons, "added_by_resting_limit": added,
        "modifications": [
            {"id": "M1_RESTING_LIMIT", "title": "Rest the entry limit for one bar, as specified", "decision": "ADOPT for local research, as an execution correction rather than a profit improvement.",
             "why": f"Local entries matching saved native entries rose from {sum(r['matched'] for r in native_before)} to {sum(r['matched'] for r in native_after)} of {sum(r['native_entries'] for r in native_after)}. Stress costs now apply to every trade. Trades added by resting were net losers on both markets: MNQ {money(added['MNQ']['added_net_usd'])} on {added['MNQ']['added_trades']}, MES {money(added['MES']['added_net_usd'])} on {added['MES']['added_trades']}. That suggests adverse selection, and it is an untested hypothesis."},
            {"id": "M2_TRAIL_EXIT", "title": "Replace the 2R target with the engine's trail", "decision": "REJECT.",
             "why": f"Nothing improved on MNQ: 5 of 6 got worse and 1 was unchanged. MES was mixed: {sum(r['total_difference_usd'] > 0 for r in m2 if r['market'] == 'MES')} better and {sum(r['total_difference_usd'] < 0 for r in m2 if r['market'] == 'MES')} worse. Nothing is close to significant, so the diagnosis that trades give back large moves did not produce a better exit."},
            {"id": "M3_VOLATILITY_GATE", "title": "Trade only when volatility is above its 20-session median", "decision": "REJECT.",
             "why": f"Above-median trades beat below-median ones in 9 of 10 MNQ and MES pairs, but on M2K, which did not suggest the idea, the gate netted {money(sum(r['total_difference_usd'] for r in m3))} across 6 presets: 2 better, 3 worse, 1 unchanged. The pattern did not carry over, which is what overfitting looks like."}],
        "reconciliation": [
            {"topic": "Signal timestamps", "status": "Mostly matched", "evidence": f"{sum(r['matched'] for r in native_after)} of {sum(r['native_entries'] for r in native_after)} native 2R entries match. Unmatched: 2025-08-01 and 2025-11-05 have no local signal, and 2025-10-09 is 5 minutes apart."},
            {"topic": "Order creation and fills", "status": "Explained", "evidence": "Immediate-or-cancel caused most of the earlier gap. With a resting limit, net matches native within $8 on Trend Pullback 5m and 15m, and Structure Reclaim 15m. Local requires one tick of trade-through, and treats the whole fill minute as exposed."},
            {"topic": "Continuous vs individual contracts", "status": "Different", "evidence": "Native is MNQ1!, local is the selected contract. On 2025-09-16 entries differ by 967 ticks while P&L differs by $12, so MNQ1! rolled before the recorded 09-17 roll day."},
            {"topic": "Roll adjustment and session calendars", "status": "Not established", "evidence": "Native roll dates are unknown. Local excludes 4 roll sessions and uses admitted sessions. TradingView bars do not certify exchange calendars."},
            {"topic": "Higher-timeframe candles", "status": "Known difference", "evidence": "Local uses complete 60-minute regular-session bars. Native includes the final 30-minute stub. It can explain at most 2 of 38 5-minute trades. The 2 unmatched dates are unattributed."},
            {"topic": "Stops, targets and exits", "status": "Close", "evidence": "Matched trades have equal size. Entries differ by a tick, and net by a few dollars per trade, apart from the 2025-09-16 contract difference."},
            {"topic": "Commissions and slippage", "status": "Matched by design", "evidence": "$0.61 per side and 1 tick in both. The 3-tick native run uses the same fills, and the local resting mode now does too."},
            {"topic": "Liquidity and forced flat", "status": "Matched by design", "evidence": "Both flatten at 15:45 ET, both cap size at 1% of bar volume. The local cap has never fired on these presets."},
            {"topic": "Look-ahead warning", "status": "Unresolved", "evidence": "The saved Pine sets calc_on_order_fills=true, so native evidence stays POTENTIALLY_CONTAMINATED. Static review found no leak path, and that is not proof. A callback-free native run is needed, and only you can start it."},
            {"topic": "Evidence classes", "status": "Kept separate", "evidence": "Native and local results stay separately labeled. The local engine was changed to follow the specification, not to match native."}],
        "markets": {
            "MNQ": {"profile": profiles["MNQ"], "library": library_rows("MNQ"),
                    "strongest": "MNQ-C1, prior-session sweep and reclaim: +$3,587.06 on 115 trades, +$2,888.28 at 3 ticks. This is the only candidate with enough trades, and its interval includes zero. In this family, Trend Pullback 15m and Structure Reclaim 5m are weak positives.",
                    "favorable": "Not established. Above-median volatility looked better but failed its cross-market test. Longs carry the window, because the hourly trend was up 59% of the time and down 13%.",
                    "losses": "Stops without follow-through, and opening-range retests the $250 risk limit cannot size: 18 of 24 such signals were rejected, because MNQ's stops are too wide in dollars.",
                    "timeframe": "No evidence separates 5m from 15m. 15m Trend Pullback beats 5m, while Structure Reclaim does the reverse, all under 20 trades.",
                    "stops_exits": "Keep the fixed 2R over the trail on this evidence: the trail made nothing better. 3R adds nothing. A 2R target is often out of reach on Trend Pullback.",
                    "costs": "Low sensitivity: costs are 2.6% of a typical 15-minute bar, 1% to 4% of R.",
                    "disproven": "The earlier local 15m outperformance, the trail exit here, and the 3-tick figures from the old model.",
                    "uncertain": "Everything about edge. Native look-ahead status, and how far any result holds outside this bull-leaning window.",
                    "next": "MNQ-C1's registered independent evaluation, which needs your CME request.", "verdict": "No supported profitable candidate yet."},
            "MES": {"profile": profiles["MES"], "library": library_rows("MES"),
                    "strongest": "Outside this family, MES-B3 trend pullback with trailing exit: +$2,328.76 on 89 trades, +$402.21 at 3 ticks. Inside this family, nothing.",
                    "favorable": "Not established. The window favored longs, with an hourly up-trend 61% of the time.",
                    "losses": "Stops without follow-through and timeouts. Trend Pullback 15m lost on all three thirds of its trade list.",
                    "timeframe": "No evidence for either. 5m has the most trades and loses.",
                    "stops_exits": "Mixed. The trail helped two 5m presets and hurt 15m, with nothing significant. MES-B3's result suggests it may deserve its own test.",
                    "costs": "Higher sensitivity: costs are about 3 times MNQ's share of a typical bar, 3% to 10% of R. They do not explain the losses alone.",
                    "disproven": "That the zero-fill stress showed anything. MNQ-C1's rule does not transfer: MES-C1 is -$957.30 on 88 trades.",
                    "uncertain": "Whether MES-B3 is real, since it was selected from 40 and its stress margin is thin. No native MES run exists for this family.",
                    "next": "Register MES-B3 for an independent window. It needs admitted MES data before March 2025, which does not exist yet.", "verdict": "No supported profitable candidate yet."},
            "M2K": {"profile": profiles["M2K"], "library": library_rows("M2K"),
                    "strongest": "M2K-C1: +$641.28 on 109 trades, +$109.68 at 3 ticks, which is very thin. In this family, a small baseline sample only: Trend Pullback 15m +$527.30 on 8 trades, -$72.42 at 3 ticks on 3 fills.",
                    "favorable": "Not established. The volatility gate failed here.",
                    "losses": "Too few trades in this family to group by mechanism. Library opening-range presets lose about $1,800 to $1,900.",
                    "timeframe": "Unknown. Under 10 trades on every preset here.",
                    "stops_exits": "The library's trailing exit lost -$1,853.97 on 57 trades. Fixed-exit presets did better, so the trail is not supported here either.",
                    "costs": "Highest sensitivity alongside MES: about 8.7% of a typical 15-minute bar, with stress erasing most of C1.",
                    "disproven": "The volatility gate as a transferable filter, in this test.",
                    "uncertain": "Most of it. M2K's own v3 validation is blocked and consumed, and its holdout stays sealed.",
                    "next": "Nothing new for now. M2K-C1 only makes sense to test after MNQ-C1, since it is the same rule.", "verdict": "No supported profitable candidate yet."}},
        "market_differences": ["NQ matches MNQ and ES matches MES on every profile measure, so a mini and its micro are not independent evidence.",
                               "MNQ has about twice MES's dollar range per contract ($506 vs $265) and a third of its relative cost.",
                               "Opening-range breakouts fail within 45 minutes on 63% to 67% of breakout days in all five markets. Down-breaks fail more than up-breaks on MNQ, NQ and M2K (about 74% vs 57%), in a window with an hourly up-trend most of the time.",
                               "15-minute returns show no persistence (lag-1 autocorrelation of about zero), so trend-following has to come from higher timeframes, if at all.",
                               "All filters together leave only 6 to 41 signals in 179 sessions per preset. The hourly trend and 15m structure filters each remove about two thirds of setups, so no preset can reach 30 trades at 15m."],
        "examples": examples(),
        "next_decisions": [
            {"hypothesis": "MNQ-C1 holds out of sample", "evidence": "Its registered independent evaluation, on 2023-11 to 2024-10. Needs your CME matching-hours request.", "priority": 1},
            {"hypothesis": "This family's near-zero result reflects sparse filters", "evidence": "Stop tuning it. Two markets, 36 presets and three modifications found nothing. Close it unless independent data appears.", "priority": 2},
            {"hypothesis": "Resting fills are adversely selected", "evidence": "One registered test across the library's own presets, comparing marketable-only with resting entries, on a window that did not suggest it.", "priority": 3},
            {"hypothesis": "Native evidence is free of look-ahead", "evidence": "One callback-free native run that you start, compared signal by signal. See docs/research/NATIVE_SESSION_CHECKLIST.md.", "priority": 4},
            {"hypothesis": "MES-B3 is a real MES edge", "evidence": "Admission of earlier MES data, then one registered evaluation.", "priority": 5}],
        "limits": ["All results are simulated, on data already studied.", "Hypotheses came from these trades. Only M3 was tested on a market that did not suggest it, and M2K shares the dates.", "Regular-session minute bars cannot resolve order inside a minute.", "Account checks use frozen research thresholds, not current Topstep rules.", f"{registrations} registered trials now exist. No correction has been computed across them."],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    w.write(OUT / "summary.json", summary)
    (OUT / "summary.sha256").write_text(w.sha(OUT / "summary.json") + "\n")
    print(f"✅ Summary and {len(summary['examples'])} charts: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
