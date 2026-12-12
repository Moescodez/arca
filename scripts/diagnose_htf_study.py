#!/usr/bin/env python3
"""Explain the sealed v2 MNQ and MES studies trade by trade, and profile each market.

Read-only over saved studies and admitted development snapshots. It runs no strategy
and creates no new trial: the funnel counts setups without pricing them, and the
market profile describes bars, not strategy outcomes. Fields under `known_at_entry`
use only completed bars. Fields under `after_entry` are hindsight, for diagnosis only.

    .venv/bin/python scripts/diagnose_htf_study.py
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_market_study as study  # noqa: E402
from src.backtest import research_signals  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research.advanced_price_action.stage1_analysis import resample_rth  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/diagnostics_v1"
MINI_BINDINGS = ROOT / "reports/futures/trade_first/v1/DATA_BINDINGS.json"
TICKS = {"MNQ": (.25, 2.), "MES": (.25, 5.), "M2K": (.10, 5.), "NQ": (.25, 20.), "ES": (.25, 50.)}
FEES = {"MNQ": 1.22, "MES": 1.22, "M2K": 1.22, "NQ": 3.78, "ES": 3.78}


def load_market_binding(market):
    if market in study.MARKETS:
        return study.load_binding(market)
    info = w.read(MINI_BINDINGS)[market]
    if w.sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise ValueError("Development snapshot hash mismatch: " + market)
    return info


def load_market(market):
    info = load_market_binding(market)
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if set(minute.session_end_date.astype(str)) != set(info["admitted_sessions"]):
        raise ValueError("Snapshot session allowlist mismatch: " + market)
    return info, minute


def context(minute):
    """15-minute context with an ATR and session fields known at each bar's close."""
    bars = resample_rth(minute, 15).reset_index(drop=True)
    prior = bars.close.shift()
    true_range = pd.concat([bars.high - bars.low, (bars.high - prior).abs(), (bars.low - prior).abs()], axis=1).max(axis=1)
    bars["atr15"] = true_range.rolling(14).mean()
    bars["atr_regime"] = bars.atr15 / bars.atr15.rolling(26 * 20, min_periods=26 * 5).median()
    bars["session_open"] = bars.groupby("session_end_date").open.transform("first")
    bars["session_high"] = bars.groupby("session_end_date").high.cummax()
    bars["session_low"] = bars.groupby("session_end_date").low.cummin()
    return bars.sort_values("bar_end_et")


def hourly_trend_age(frame):
    """Consecutive completed entry bars with the same hourly trend, ending at each bar."""
    trend = frame.trend.fillna(0).astype(int)
    return trend.groupby((trend != trend.shift()).cumsum()).cumcount() + 1


def mechanism(exit_reason, mfe_r, net):
    if exit_reason.startswith("TARGET"):
        return "TARGET_REACHED"
    if exit_reason in ("STOP", "GAP_STOP"):
        if mfe_r < .5:
            return "STOP_NO_FOLLOW_THROUGH"
        return "STOP_AFTER_1R_FAVORABLE" if mfe_r >= 1 else "STOP_AFTER_PARTIAL_MOVE"
    if exit_reason == "FORCED_FLAT_1545":
        return "TIMEOUT_IN_PROFIT" if net > 0 else "TIMEOUT_AT_LOSS"
    return "RISK_LIQUIDATION"


def trade_row(market, config, t, minute_by_session, frame, ctx):
    tick, point = TICKS[market]
    d, qty = t["direction"], t["quantity"]
    when = pd.Timestamp(t["signal_time"])
    bar = frame[frame.bar_end_et == when].iloc[0]
    known = ctx[ctx.bar_end_et <= when].iloc[-1]
    risk_points = abs(t["entry"] - t["initial_stop"])
    path = minute_by_session[t["session"]]
    held = path[(path.bar_start_et >= pd.Timestamp(t["entry_time"])) & (path.bar_start_et <= pd.Timestamp(t["exit_time"]))]
    rest = path[(path.bar_start_et >= pd.Timestamp(t["entry_time"])) & (path.bar_start_et.dt.hour * 60 + path.bar_start_et.dt.minute < 945)]
    favorable = (held.high - t["entry"]).max() if d == 1 else (t["entry"] - held.low).max()
    adverse = (t["entry"] - held.low).max() if d == 1 else (held.high - t["entry"]).max()
    day_favorable = (rest.high - t["entry"]).max() if d == 1 else (t["entry"] - rest.low).max()
    slip_ticks = 1 + (0 if t["exit_reason"].startswith("TARGET") else 1)
    slip_usd = slip_ticks * tick * point * qty
    atr = float(known.atr15) if np.isfinite(known.atr15) else None
    net = t["net_pnl"]
    mfe_r = max(0., float(favorable)) / risk_points
    return {
        "market": market, "preset": config["id"], "family": config["family"], "tf": config["tf"], "exit_rule": config["exit"],
        "session": t["session"], "contract": t["contract"], "direction": "long" if d == 1 else "short",
        "signal_time": t["signal_time"], "entry_time": t["entry_time"], "exit_time": t["exit_time"],
        "entry": t["entry"], "stop": t["initial_stop"], "target": t["target"], "exit": t["exit"], "exit_reason": t["exit_reason"],
        "quantity": qty, "gross_usd": t["gross_pnl"], "fees_usd": t["fees"], "modeled_slippage_usd": slip_usd, "net_usd": net,
        "risk_usd": t["initial_risk_usd"], "net_r": t["net_r"],
        # Known at entry.
        "hour_trend": int(bar.trend), "hour_trend_age_bars": int(bar.trend_age),
        "stop_ticks": round(risk_points / tick, 1), "stop_atr": round(risk_points / atr, 3) if atr else None,
        "cost_r": round((t["fees"] + slip_usd) / t["initial_risk_usd"], 4),
        "minutes_after_open": int((when - when.normalize()).total_seconds() // 60 - 570),
        "move_from_open_atr": round(d * (bar.close - known.session_open) / atr, 3) if atr else None,
        "vol_regime_ratio": round(float(known.atr_regime), 3) if np.isfinite(known.atr_regime) else None,
        # Hindsight, for diagnosis only.
        "mfe_r_to_exit": round(mfe_r, 3), "mae_r_to_exit": round(max(0., float(adverse)) / risk_points, 3),
        "mfe_r_to_1545": round(max(0., float(day_favorable)) / risk_points, 3),
        "minutes_held": len(held), "ambiguous_stop_target": t["ambiguous_stop_target"],
        "mechanism": mechanism(t["exit_reason"], mfe_r, net), "costs_exceed_gross_win": bool(0 < t["gross_pnl"] <= t["fees"] + slip_usd),
    }


def concentration(rows):
    nets = np.array([r["net_usd"] for r in rows])
    if not len(nets):
        return {}
    ordered = np.sort(nets)[::-1]
    wins, losses = nets[nets > 0], nets[nets < 0]
    return {"trades": len(nets), "net_usd": round(float(nets.sum()), 2), "win_rate": round(float((nets > 0).mean()), 3),
            "avg_win_usd": round(float(wins.mean()), 2) if len(wins) else None, "avg_loss_usd": round(float(losses.mean()), 2) if len(losses) else None,
            "net_without_best_trade": round(float(nets.sum() - ordered[0]), 2),
            "net_without_best_two": round(float(nets.sum() - ordered[:2].sum()), 2),
            "best_trade_usd": round(float(ordered[0]), 2), "worst_trade_usd": round(float(ordered[-1]), 2),
            "mean_trade_usd": round(float(nets.mean()), 2), "t_stat": round(float(nets.mean() / (nets.std(ddof=1) / np.sqrt(len(nets)))), 2) if len(nets) > 2 else None,
            "total_fees_usd": round(sum(r["fees_usd"] for r in rows), 2), "total_slippage_usd": round(sum(r["modeled_slippage_usd"] for r in rows), 2),
            "mean_stop_ticks": round(float(np.mean([r["stop_ticks"] for r in rows])), 1), "mean_cost_r": round(float(np.mean([r["cost_r"] for r in rows])), 3),
            "median_mfe_r": round(float(np.median([r["mfe_r_to_exit"] for r in rows])), 2), "median_mae_r": round(float(np.median([r["mae_r_to_exit"] for r in rows])), 2),
            "median_mfe_r_to_1545": round(float(np.median([r["mfe_r_to_1545"] for r in rows])), 2),
            "mechanisms": dict(Counter(r["mechanism"] for r in rows)), "by_direction": {s: round(sum(r["net_usd"] for r in rows if r["direction"] == s), 2) for s in ("long", "short")}}


def group_net(rows, key):
    grouped = defaultdict(list)
    for row in rows:
        grouped[key(row)].append(row["net_usd"])
    return {str(k): {"trades": len(v), "net_usd": round(sum(v), 2)} for k, v in sorted(grouped.items(), key=lambda kv: str(kv[0]))}


def fill_gap(market, minute, decisions):
    """Next-minute open against signal close, in ticks, signed so positive is adverse."""
    tick = TICKS[market][0]
    opens = minute.set_index("bar_start_et").open
    gaps = []
    for d in decisions:
        when = pd.Timestamp(d["signal_time"])
        if when in opens.index:
            gaps.append(round(d["direction"] * (float(opens[when]) - d["signal_close"]) / tick, 2))
    return gaps


def funnel(frame, minute, info, family, tf):
    """Setups surviving each filter. Counts only: none of these are priced."""
    config = {"id": "funnel", "family": family, "tf": tf, "exit": "2R", "reward_risk": 2, "htf": True}

    def count(trend_on, structure_on):
        total = 0
        for side in (1, -1):
            view = frame.copy()
            if not trend_on:
                view["trend"] = side
            if not structure_on:
                view["structure_long"] = True
                view["structure_short"] = True
            rows = research_signals.signals(config, minute, view, info)
            total += sum(r["direction"] == side for r in rows)
        return total

    return {"setup_in_window": count(False, False), "plus_hour_trend": count(True, False),
            "plus_15m_structure": count(False, True), "all_filters": count(True, True)}


def market_profile(market, info, minute):
    tick, point = TICKS[market]
    cost_usd = FEES[market] + 2 * tick * point
    days, breaks = [], []
    for day in info["evaluation_sessions"]:
        m = minute[minute.session_end_date.astype(str) == day]
        if len(m) != 390:
            continue
        oh, ol = float(m.iloc[:15].high.max()), float(m.iloc[:15].low.min())
        o, c = float(m.iloc[0].open), float(m.iloc[-1].close)
        days.append({"day": day, "range": float(m.high.max() - m.low.min()), "or_range": oh - ol, "change": c - o})
        five = resample_rth(m, 5).reset_index(drop=True)
        clock = five.bar_end_et.dt.hour * 60 + five.bar_end_et.dt.minute
        window = five[(clock >= 590) & (clock <= 690)]
        hit = window[(window.close >= oh + tick) | (window.close <= ol - tick)]
        if hit.empty:
            continue
        first = hit.iloc[0]
        side = 1 if first.close >= oh + tick else -1
        level = oh if side == 1 else ol
        later = five[five.bar_end_et > first.bar_end_et]
        next45 = later[later.bar_end_et <= first.bar_end_et + pd.Timedelta(minutes=45)]
        failed = bool(((next45.close < level) if side == 1 else (next45.close > level)).any())
        extension = float((later.high.max() - level) if side == 1 else (level - later.low.min())) if len(later) else 0.
        breaks.append({"side": side, "failed_within_45m": failed, "extension_or": extension / (oh - ol) if oh > ol else 0.,
                       "closed_beyond": bool(side * (c - level) > 0), "minutes": int(first.bar_end_et.hour * 60 + first.bar_end_et.minute - 570)})
    daily, broke = pd.DataFrame(days), pd.DataFrame(breaks)
    fifteen = resample_rth(minute, 15).reset_index(drop=True)
    fifteen = fifteen[fifteen.session_end_date.isin(info["evaluation_sessions"])]
    returns = fifteen.close.diff()[fifteen.session_end_date == fifteen.session_end_date.shift()]
    bar_range = fifteen.high - fifteen.low
    frame = w.features(minute, 15)
    frame = frame[frame.session_end_date.isin(info["evaluation_sessions"])]
    state = frame.trend.fillna(0).astype(int)
    runs = (state != state.shift()).cumsum()
    run_lengths = state.groupby(runs).size()
    touch = frame[(state != 0)]
    touched = ((touch.trend == 1) & (touch.low <= touch.ema20)) | ((touch.trend == -1) & (touch.high >= touch.ema20))
    hours = minute[minute.session_end_date.isin(info["evaluation_sessions"])].copy()
    hours["half_hour"] = (hours.bar_start_et.dt.hour * 60 + hours.bar_start_et.dt.minute - 570) // 30
    by_half = hours.groupby(["session_end_date", "half_hour"]).agg(high=("high", "max"), low=("low", "min"))
    half_range = (by_half.high - by_half.low).groupby("half_hour").median()
    return {"market": market, "sessions": len(daily), "tick": tick, "point_value": point, "round_turn_cost_usd_with_2_ticks": round(cost_usd, 2),
            "median_day_range_ticks": round(float(daily.range.median() / tick), 1), "median_day_range_usd_one_contract": round(float(daily.range.median() * point), 2),
            "median_or15_range_ticks": round(float(daily.or_range.median() / tick), 1), "or15_share_of_day_range": round(float((daily.or_range / daily.range).median()), 3),
            "median_15m_bar_range_ticks": round(float(bar_range.median() / tick), 1),
            "cost_as_share_of_median_15m_bar": round(float(cost_usd / (bar_range.median() * point)), 4),
            "cost_as_share_of_median_day_range": round(float(cost_usd / (daily.range.median() * point)), 4),
            "up_day_share": round(float((daily.change > 0).mean()), 3), "mean_open_to_close_ticks": round(float(daily.change.mean() / tick), 1),
            "or_break_day_share": round(len(broke) / len(daily), 3), "or_break_up_share": round(float((broke.side == 1).mean()), 3),
            "or_break_failed_within_45m": round(float(broke.failed_within_45m.mean()), 3),
            "or_break_failed_up": round(float(broke[broke.side == 1].failed_within_45m.mean()), 3), "or_break_failed_down": round(float(broke[broke.side == -1].failed_within_45m.mean()), 3),
            "or_break_closed_beyond_level": round(float(broke.closed_beyond.mean()), 3), "or_break_median_extension_or": round(float(broke.extension_or.median()), 2),
            "lag1_autocorr_15m_returns": round(float(returns.autocorr()), 3),
            "hour_trend_share_up": round(float((state == 1).mean()), 3), "hour_trend_share_down": round(float((state == -1).mean()), 3), "hour_trend_share_flat": round(float((state == 0).mean()), 3),
            "hour_trend_median_run_15m_bars": float(run_lengths.median()),
            "ema20_touch_share_of_trending_15m_bars": round(float(touched.mean()), 3),
            "median_30m_range_ticks_by_half_hour": {str(int(k)): round(float(v / tick), 1) for k, v in half_range.items()}}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    all_rows, presets, fill, funnels = [], {}, {}, {}
    for market in ("MNQ", "MES"):
        info, minute = load_market(market)
        folder = study.study_folder(market)
        if w.read(folder / "verification.json")["verification"] != "PASSED":
            raise ValueError("Study is not verified: " + market)
        by_session = {str(k): g for k, g in minute.groupby("session_end_date")}
        ctx = context(minute)
        frames = {}
        for tf in (5, 15):
            frame = w.features(minute, tf)
            frame["trend_age"] = hourly_trend_age(frame)
            frames[tf] = frame
        plan = w.read(folder / "registration.json")
        gaps = {}
        for preset in plan["presets"]:
            config = preset["config"]
            run = folder / "runs" / config["id"]
            base, stress = w.read(run / "base.json"), w.read(run / "stress_3_tick.json")
            rows = [trade_row(market, config, t, by_session, frames[config["tf"]], ctx) for t in base["trades"]]
            all_rows += rows
            base_times = {t["signal_time"] for t in base["trades"]}
            net_by_signal = {r["signal_time"]: r["net_usd"] for r in rows}
            stress_times = {t["signal_time"] for t in stress["trades"]}
            presets[config["id"]] = {**concentration(rows), "market": market, "family": config["family"], "tf": config["tf"], "exit_rule": config["exit"],
                                     "signals": len(base["decisions"]), "signal_dispositions": dict(Counter(str(d["disposition"]) for d in base["decisions"])),
                                     "by_month": group_net(rows, lambda r: r["session"][:7]), "by_vol_regime": group_net(rows, lambda r: "unknown" if r["vol_regime_ratio"] is None else "above_median" if r["vol_regime_ratio"] >= 1 else "below_median"),
                                     "by_time": group_net(rows, lambda r: "first_hour_after_0950" if r["minutes_after_open"] <= 110 else "later"),
                                     "three_tick": {"fills": len(stress["trades"]), "net_usd": round(sum(t["net_pnl"] for t in stress["trades"]), 2),
                                                    "same_signals_at_base_net_usd": round(sum(net_by_signal[s] for s in stress_times & base_times), 2),
                                                    "fills_not_in_base": len(stress_times - base_times)}}
            key = (config["family"], config["tf"])
            gaps.setdefault(key, fill_gap(market, minute, base["decisions"]))
        pooled = [g for values in gaps.values() for g in values]
        fill[market] = {"signals": len(pooled), "median_adverse_gap_ticks": float(np.median(pooled)),
                        "fills_at_1_tick_share": round(float(np.mean([g <= 0 for g in pooled])), 3), "fills_at_3_ticks_share": round(float(np.mean([g <= -2 for g in pooled])), 3),
                        "abs_gap_median_ticks": float(np.median(np.abs(pooled))), "by_family_tf": {f"{k[0]}-{k[1]}": {"signals": len(v), "fill_1_tick": round(float(np.mean([g <= 0 for g in v])), 3) if v else None,
                        "fill_3_ticks": round(float(np.mean([g <= -2 for g in v])), 3) if v else None} for k, v in gaps.items()}}
        funnels[market] = {f"{family}-{tf}": funnel(frames[tf], minute, info, family, tf) for family in w.FAMILIES for tf in (5, 15)}
    profiles = {}
    for market in TICKS:
        info, minute = load_market(market)
        profiles[market] = market_profile(market, info, minute)
    w.write(OUT / "preset_diagnostics.json", presets)
    w.write(OUT / "fill_mechanics.json", fill)
    w.write(OUT / "signal_funnel.json", funnels)
    w.write(OUT / "market_profiles.json", profiles)
    w.write(OUT / "trades.json", all_rows)
    with (OUT / "trades.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, list(all_rows[0]))
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"✅ {len(all_rows)} trade rows across {len(presets)} presets, {len(profiles)} market profiles: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
