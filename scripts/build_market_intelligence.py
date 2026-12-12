#!/usr/bin/env python3
"""Market intelligence, M1 and M2: one comparable strategy-market matrix and the trade behaviour behind it.

Reads saved, verified ledgers and the admitted development bars only. Runs no engine, registers nothing and
opens no reserved window. Comparable set: the frozen trade-first engine (IOC ATR limit, 1-minute execution) on
the same development window, 2025-04-14 to 2026-01-02, for 11 markets. Other execution models are listed
separately, never ranked against it.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/build_market_intelligence.py
"""
from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "reports/futures/claude_research/market_intelligence_v1"
TF = ROOT / "reports/futures/trade_first"
CR = ROOT / "reports/futures/claude_research"
RECORD = CR / "strategy_market_record_v1/record.json"
FUTURES = {"MNQ": ("micro_extension_v1", .25, 2.0), "MES": ("micro_extension_v1", .25, 5.0), "M2K": ("v1", .1, 5.0), "NQ": ("v1", .25, 20.0), "ES": ("v1", .25, 50.0)}
STOCKS = ["SPY", "QQQ", "IWM", "SMH", "NVDA", "JPM"]
CONFIGS = {"A1": "OR15 breakout 1m", "A2": "OR15 retest 1m", "A3": "OR15 retest 5m", "B1": "Trend pullback, structural stop", "B2": "Trend pullback, ATR stop",
           "B3": "Trend pullback, trailing exit", "C1": "Prior-session sweep and reclaim", "C2": "Sweep and reclaim with HTF filter"}
FAMILY = {"A": "Breakout and retest", "B": "Trend continuation", "C": "Failed breakout and reclaim"}
COMMON = ("A2", "B3", "C1")


def rows(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def stock_run(market: str, config: str, folder: Path) -> Path:
    name = f"TF-C1-CROSS-{market}-v1" if config == "C1" and market in ("SPY", "QQQ", "IWM") else f"TF-FAMILY-{market}-{config}-v1"
    return folder / "runs" / name


def clustered_t(values: list[float], keys: list[str]) -> tuple[float, float]:
    """Mean per trade and its t statistic with trades on the same session treated as one cluster."""
    n = len(values)
    if n < 2:
        return (values[0] if values else 0.0), 0.0
    mean = sum(values) / n
    groups = defaultdict(float)
    for v, k in zip(values, keys):
        groups[k] += v - mean
    g = len(groups)
    if g < 2:
        return mean, 0.0
    se = math.sqrt(g / (g - 1) * sum(e * e for e in groups.values())) / n
    return mean, (mean / se if se > 0 else 0.0)


def p_two_sided(t: float, df: int) -> float:
    from math import erf, sqrt
    # Normal approximation is adequate for the session counts here (40 to 170 clusters).
    return 2 * (1 - 0.5 * (1 + erf(abs(t) / sqrt(2))))


def drawdown(nets: list[float]) -> float:
    peak = equity = worst = 0.0
    for net in nets:
        equity += net
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return worst


def behaviour(trades: list[dict], tick_value: float | None) -> dict:
    nets = [float(t["net_pnl"]) for t in trades]
    rs = [float(t["net_r"]) for t in trades]
    sessions = [t["session"] for t in trades]
    mean_r, t_r = clustered_t(rs, sessions)
    gains, losses = sum(x for x in nets if x > 0), -sum(x for x in nets if x < 0)
    risk_points = [abs(float(t["entry"]) - float(t["initial_stop"])) or float("nan") for t in trades]
    mfe = [float(t["mfe_lower_points"]) / r for t, r in zip(trades, risk_points) if r == r and t.get("mfe_lower_points") not in (None, "")]
    mae = [float(t["mae_lower_points"]) / r for t, r in zip(trades, risk_points) if r == r and t.get("mae_lower_points") not in (None, "")]
    losers_first_up = sum(1 for t, r in zip(trades, risk_points) if float(t["net_pnl"]) < 0 and r == r and float(t.get("mfe_lower_points") or 0) >= r)
    minutes = [(datetime.fromisoformat(t["exit_time"]) - datetime.fromisoformat(t["entry_time"])).total_seconds() / 60 for t in trades]
    hours = defaultdict(list)
    for t in trades:
        hm = t["entry_time"][11:16]
        hours["09:50-10:29" if hm < "10:30" else "10:30-11:30" if hm <= "11:30" else "later"].append(float(t["net_r"]))
    side = {name: [float(t["net_r"]) for t in trades if (t["direction"] in ("1", "1.0")) == (name == "long")] for name in ("long", "short")}
    ordered_days = sorted(set(sessions))
    thirds = np.array_split(np.array(ordered_days), 3) if ordered_days else []
    third_net = [round(sum(n for n, s in zip(nets, sessions) if s in set(part)), 2) for part in thirds]
    best = max(nets) if nets else 0.0
    top5 = sum(sorted(nets, reverse=True)[:5])
    reasons = defaultdict(int)
    for t in trades:
        reasons["target" if "TARGET" in t["exit_reason"] else "flat" if "FLAT" in t["exit_reason"] else "trail" if "TRAIL" in t["exit_reason"] else "stop"] += 1
    contracts = sum(int(float(t["quantity"])) for t in trades)
    out = {"trades": len(trades), "sessions": len(set(sessions)), "net_usd": round(sum(nets), 2), "expectancy_r": round(mean_r, 3), "t_session_clustered": round(t_r, 2),
           "profit_factor": round(gains / losses, 2) if losses else None, "max_closed_drawdown_usd": round(drawdown(nets), 2),
           "net_without_best_usd": round(sum(nets) - best, 2), "top5_share_of_gross_wins": round(top5 / gains, 2) if gains else None,
           "thirds_net_usd": third_net, "positive_thirds": sum(x > 0 for x in third_net), "win_rate": round(sum(x > 0 for x in nets) / len(nets), 2) if nets else None,
           "exit_mix": dict(reasons), "mean_mfe_r": round(float(np.mean(mfe)), 2) if mfe else None, "mean_mae_r": round(float(np.mean(mae)), 2) if mae else None,
           "losers_up_1r_first": losers_first_up, "median_minutes": round(float(np.median(minutes)), 1) if minutes else None,
           "r_by_entry_time": {k: {"trades": len(v), "mean_r": round(float(np.mean(v)), 3)} for k, v in sorted(hours.items())},
           "r_by_side": {k: {"trades": len(v), "mean_r": round(float(np.mean(v)), 3) if v else None} for k, v in side.items()}}
    if tick_value and contracts:
        out["breakeven_extra_ticks_per_side"] = round(sum(nets) / (2 * tick_value * contracts), 2)
    return out


def comparable_units() -> list[dict]:
    units = []
    for market, (folder, tick, point) in FUTURES.items():
        for config in CONFIGS:
            base = TF / folder / "results" / market / config / "slip1" / "trades.csv"
            if not base.exists():
                continue
            trades = rows(base)
            stress = rows(TF / folder / "results" / market / config / "slip3" / "trades.csv")
            unit = {"market": market, "asset": "Futures", "config": config, "strategy": CONFIGS[config], "family": FAMILY[config[0]],
                    "source": str(base.relative_to(ROOT)), "stress_net_usd": round(sum(float(t["net_pnl"]) for t in stress), 2), "stress_kind": "3 ticks, engine rerun",
                    "stress_trades": len(stress), **behaviour(trades, tick * point)}
            units.append(unit)
    families = CR / "cross_market_families_v1"
    cards = {c["id"]: c for c in json.loads((families / "results.json").read_text())["cards"]}
    c1cards = {c["id"]: c for c in json.loads((CR / "c1_cross_market_v1/results.json").read_text()).get("cards", [])} if (CR / "c1_cross_market_v1/results.json").exists() else {}
    earlier = {c["market"]: c for c in json.loads((CR / "c1_earlier_window_v1/results.json").read_text())["cards"]}
    for market in STOCKS:
        for config in COMMON:
            folder = stock_run(market, config, families)
            if not (folder / "trades.csv").exists():
                continue
            card = cards.get(folder.name) or c1cards.get(folder.name) or {}
            cost = card.get("same_fill_cost", {}).get("2", {})
            unit = {"market": market, "asset": "ETF" if market in ("SPY", "QQQ", "IWM", "SMH") else "Stock", "config": config, "strategy": CONFIGS[config],
                    "family": FAMILY[config[0]], "source": str((folder / "trades.csv").relative_to(ROOT)), "stress_net_usd": round(cost["net_usd"], 2) if cost else None,
                    "stress_kind": "same fills plus 2 bps per side", "stress_trades": cost.get("fills"),
                    "breakeven_extra_bps_per_side": round(card["breakeven_extra_bps_per_side"], 2) if "breakeven_extra_bps_per_side" in card else None,
                    **behaviour(rows(folder / "trades.csv"), None)}
            if config == "C1" and market in earlier:
                stats = earlier[market]["statistics"]
                unit["earlier_window"] = {"window": "2024-11-04 to 2025-03-14", "trades": stats["trades"], "net_usd": round(stats["net_usd"], 2),
                                          "expectancy_r": round(stats.get("expectancy_r", float("nan")), 3)}
            units.append(unit)
    return units


def grade(unit: dict) -> str:
    if unit["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if unit["net_usd"] <= 0 or unit["expectancy_r"] <= 0:
        # Dollars alone can mislead when position sizes vary; the R expectancy must also be positive.
        return "NO_EDGE_OBSERVED"
    if unit["stress_net_usd"] is not None and unit["stress_net_usd"] <= 0:
        return "FAILS_COSTS"
    if unit["net_without_best_usd"] <= 0 or unit["positive_thirds"] < 2:
        return "FRAGILE"
    return "EXPLORATORY_CANDIDATE"


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    order = sorted(pvalues, key=pvalues.get)
    out, running = {}, 0.0
    for i, key in enumerate(order):
        running = max(running, min(1.0, pvalues[key] * (len(order) - i)))
        out[key] = round(running, 3)
    return out


def environment() -> dict:
    """Per-market behaviour of the admitted development bars, regular hours only, evaluation sessions."""
    import run_cross_market_families as families
    out = {}
    frames = {}
    for market, (folder, *_ ) in FUTURES.items():
        binding = json.loads((TF / folder / "DATA_BINDINGS.json").read_text())[market]
        frame = pd.read_pickle(ROOT / binding["snapshot"])
        frames[market] = frame[frame.session_end_date.astype(str).isin(binding["evaluation_sessions"])]
    for market in STOCKS:
        path = ROOT / "data/equity_pilot_v1" / f"{market}.pkl.gz"
        if path.exists():
            frame = pd.read_pickle(path)
        else:
            frame, _, _ = families.load_market(market)
        frames[market] = frame[frame.session_end_date.astype(str) >= "2025-04-14"]
    for market, frame in frames.items():
        frame = frame.sort_values("bar_start_et")
        clock = frame.bar_start_et.dt.hour * 60 + frame.bar_start_et.dt.minute
        frame = frame[(clock >= 570) & (clock <= 959)].copy()
        frame["bucket"] = ((frame.bar_start_et.dt.hour * 60 + frame.bar_start_et.dt.minute - 570) // 5)
        five = frame.groupby(["session_end_date", "bucket"]).agg(o=("open", "first"), h=("high", "max"), l=("low", "min"), c=("close", "last")).reset_index()
        five["ret"] = np.log(five.c / five.o)
        vr, days, prev = [], [], None
        stats = defaultdict(int)
        for day, g in five.groupby("session_end_date", sort=True):
            r = g.ret.to_numpy()
            if len(r) >= 24:
                k = 6
                blocks = r[: len(r) // k * k].reshape(-1, k).sum(axis=1)
                if r.var() > 0:
                    vr.append(blocks.var() / (k * r.var()))
            day_h, day_l, day_o, day_c = g.h.max(), g.l.min(), g.o.iloc[0], g.c.iloc[-1]
            rng = day_h - day_l
            or_h, or_l = g.h.iloc[:3].max(), g.l.iloc[:3].min()
            days.append({"or_share": (or_h - or_l) / rng if rng else np.nan, "trend_day": abs(day_c - day_o) / rng if rng else np.nan,
                         "range_pct": rng / day_o * 100})
            window = g[(g.bucket >= 4) & (g.bucket <= 23)]
            broke_up, broke_down = (g.h.iloc[3:] > or_h).any(), (g.l.iloc[3:] < or_l).any()
            if broke_up or broke_down:
                stats["or_breaks"] += 1
                stats["or_follow"] += int((broke_up and day_c > or_h) or (broke_down and day_c < or_l))
            if prev is not None:
                swept_low, swept_high = (window.l < prev[1]).any(), (window.h > prev[0]).any()
                if swept_low or swept_high:
                    stats["sweeps"] += 1
                    reclaim = (swept_low and (window.c > prev[1]).any() and day_c > prev[1]) or (swept_high and (window.c < prev[0]).any() and day_c < prev[0])
                    stats["sweep_reclaim_held"] += int(reclaim)
            prev = (day_h, day_l)
        d = pd.DataFrame(days)
        out[market] = {"sessions": len(d), "variance_ratio_30m": round(float(np.median(vr)), 3) if vr else None,
                       "opening_range_share_of_day": round(float(d.or_share.median()), 3), "trend_day_share": round(float((d.trend_day > .6).mean()), 3),
                       "median_day_range_pct": round(float(d.range_pct.median()), 3),
                       "or_break_follow_through": round(stats["or_follow"] / stats["or_breaks"], 3) if stats["or_breaks"] else None,
                       "prior_level_sweep_days": round(stats["sweeps"] / max(len(d) - 1, 1), 3),
                       "sweep_reclaim_held_rate": round(stats["sweep_reclaim_held"] / stats["sweeps"], 3) if stats["sweeps"] else None}
    return out


def other_models() -> list[dict]:
    record = json.loads(RECORD.read_text())
    keep = []
    for r in record["rows"]:
        if r["execution_model"] == "trade_first_ioc_atr_limit":
            continue
        keep.append({k: r.get(k) for k in ("market", "family", "strategy", "timeframe", "execution_model", "status", "trades", "net_usd", "stress_net_usd", "disposition", "current", "source")})
    return keep


# The research decision per market, as argued in REPORT.md. Judgement, stated once, shown next to the figures.
DECISIONS = {
    "MNQ": "Independent evaluation needed (A1, blocked on licensed data)",
    "NVDA": "Exploratory: selection risk, chosen after two windows",
    "QQQ": "Exploratory: fails +2 bps; shares most days with MNQ",
    "MES": "Exploratory: profit is long-side only, likely market drift",
    "SPY": "No robust edge; B3 long bias as on MES",
    "JPM": "Not stable: earlier window negative",
    "IWM": "No credible edge",
    "M2K": "No credible edge",
    "SMH": "No credible edge",
    "NQ": "Mini sizing leaves too few fills; use MNQ",
    "ES": "Mini sizing leaves too few fills; use MES",
}
RANK = {"EXPLORATORY_CANDIDATE": 0, "FAILS_COSTS": 1, "FRAGILE": 2, "NO_EDGE_OBSERVED": 3, "INSUFFICIENT_SAMPLE": 4}


def by_market(units: list[dict]) -> list[dict]:
    out = []
    for market in sorted({u["market"] for u in units}, key=lambda m: list(DECISIONS).index(m) if m in DECISIONS else 99):
        mine = [u for u in units if u["market"] == market]
        best = min(mine, key=lambda u: (RANK[u["grade"]], -u["expectancy_r"] * u["trades"]))
        traded = max(u["trades"] for u in mine)
        out.append({"market": market, "asset": best["asset"], "strongest": f"{best['config']} {best['strategy']}" if best["grade"] != "INSUFFICIENT_SAMPLE" else f"None with 30+ trades (at most {traded})", "trades": best["trades"],
                    "expectancy_r": best["expectancy_r"], "total_r": round(best["expectancy_r"] * best["trades"], 1), "net_usd": best["net_usd"],
                    "stress_net_usd": best["stress_net_usd"], "stress_kind": best["stress_kind"], "grade": best["grade"], "decision": DECISIONS.get(market, "")})
    return out


def main() -> None:
    units = comparable_units()
    pvalues = {f"{u['market']}-{u['config']}": p_two_sided(u["t_session_clustered"], u["sessions"] - 1) for u in units if u["trades"] >= 2}
    adjusted = holm(pvalues)
    for u in units:
        key = f"{u['market']}-{u['config']}"
        u["p_unadjusted"] = round(pvalues.get(key, 1.0), 3)
        u["holm_p_across_matrix"] = adjusted.get(key, 1.0)
        u["grade"] = grade(u)
    env = environment()
    record = json.loads(RECORD.read_text())
    others = other_models()
    summary = {"created_at": datetime.now(timezone.utc).isoformat(), "registry_registrations": None, "record_rows": record["row_count"],
               "comparable_units": len(units), "markets": sorted({u["market"] for u in units}), "other_model_rows": len(others),
               "other_model_current_rows": sum(1 for o in others if o["current"]), "grades": {}}
    from src.research import experiment_registry as registry
    summary["registry_registrations"] = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    for u in units:
        summary["grades"][u["grade"]] = summary["grades"].get(u["grade"], 0) + 1
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "matrix.json").write_text(json.dumps({"summary": summary, "by_market": by_market(units), "comparable": units, "environment": env, "other_models": others}, indent=2, default=str))
    with (OUT / "matrix.csv").open("w", newline="") as handle:
        fields = ["market", "asset", "config", "strategy", "family", "trades", "sessions", "net_usd", "stress_net_usd", "stress_kind", "expectancy_r", "t_session_clustered",
                  "p_unadjusted", "holm_p_across_matrix", "profit_factor", "max_closed_drawdown_usd", "net_without_best_usd", "positive_thirds", "breakeven_extra_ticks_per_side",
                  "breakeven_extra_bps_per_side", "grade", "source"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(units)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
