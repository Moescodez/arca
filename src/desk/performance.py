"""Desk performance analytics from the journal only, one mode at a time (LIVE and PAPER are never combined).

R per trade = net P&L / the plan's maximum loss (risk check at PLAN). Fees: the reported fees when given, otherwise the
pinned Robinhood fee model (src/desk/risk.order_fees). Corrections are applied before any figure is computed.
Below 30 closed trades every figure is descriptive only. Nothing here is evidence of an edge.
"""
from __future__ import annotations

import random
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from src.desk import journal, risk

ET = ZoneInfo("America/New_York")
MIN_SAMPLE = 30
MIN_BOOTSTRAP = 10


def _session(fill_time: str) -> str:
    t = datetime.fromisoformat(fill_time.replace("Z", "+00:00")).astimezone(ET)
    minutes = t.hour * 60 + t.minute
    return "open (09:30-10:30)" if minutes < 630 else "midday (10:30-14:00)" if minutes < 840 else "close (14:00-16:00)"


def _apply_corrections(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    fixed = {e["event_id"]: {**e, "payload": dict(e["payload"])} for e in events}
    for e in events:
        if e["event_type"] == "CORRECTION":
            p = e["payload"]
            if p["target_event_id"] in fixed:
                fixed[p["target_event_id"]]["payload"][p["field"]] = p["new_value"]
    return [fixed[e["event_id"]] for e in events if e["event_type"] != "CORRECTION"]


def _fees(fill: Dict[str, Any], side: str, config: Dict[str, Any]) -> float:
    if fill.get("fees_usd") is not None:
        return float(fill["fees_usd"])
    return risk.order_fees(fill["quantity"], side, fill["avg_price"], config["fees"])["total"]


def closed_trades(rows: List[Dict[str, Any]], mode: str, config: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    if mode not in journal.MODES:
        raise ValueError("mode must be LIVE or PAPER")
    config = config or risk.load_config()
    out = []
    for trade_id, events in journal._trades(r for r in rows if r["mode"] == mode).items():
        events = _apply_corrections(events)
        plan = events[0]
        if plan["event_type"] != "PLAN":
            continue
        entries = [e["payload"] for e in events if e["event_type"] == "ENTRY_REPORTED"]
        exits = [e["payload"] for e in events if e["event_type"] == "EXIT_REPORTED"]
        qty_in, qty_out = sum(f["quantity"] for f in entries), sum(f["quantity"] for f in exits)
        if not entries or qty_in != qty_out:
            continue  # open or never entered: not a closed trade
        cost = sum(f["quantity"] * f["avg_price"] * 100 for f in entries) + sum(_fees(f, "buy", config) for f in entries)
        proceeds = sum(f["quantity"] * f["avg_price"] * 100 for f in exits) - sum(_fees(f, "sell", config) for f in exits)
        pnl = round(proceeds - cost, 2)
        planned = plan["payload"]["risk"].get("proposed_max_loss_usd") or plan["payload"]["risk"].get("max_loss_per_contract_usd")
        breaches = sorted({b for e in events for b in e["payload"].get("breaches", [])})
        reviews = [e["payload"] for e in events if e["event_type"] == "REVIEW"]
        rev = reviews[-1] if reviews else None
        entry_px = sum(f["quantity"] * f["avg_price"] for f in entries) / qty_in
        excursion = {}
        if rev:
            if rev.get("mfe_premium") is not None:
                excursion["mfe_usd"] = round((rev["mfe_premium"] - entry_px) * 100 * qty_in, 2)
            if rev.get("mae_premium") is not None:
                excursion["mae_usd"] = round((rev["mae_premium"] - entry_px) * 100 * qty_in, 2)
            for k in ("mfe_usd", "mae_usd"):
                if k in excursion and planned:
                    excursion[k.replace("_usd", "_r")] = round(excursion[k] / planned, 4)
        out.append({"trade_id": trade_id, "underlying": plan["payload"]["underlying"], "structure": plan["payload"]["structure"],
                    "setup_tags": plan["payload"]["setup_tags"], "session": _session(entries[0]["fill_time"]),
                    "closed_at": max(f["fill_time"] for f in exits), "pnl_usd": pnl,
                    "r": round(pnl / planned, 4) if planned else None, "breaches": breaches,
                    "conviction": plan["payload"].get("conviction"), "reviewed": rev is not None,
                    "mistake_tags": rev["mistake_tags"] if rev else [], **excursion})
    return sorted(out, key=lambda t: t["closed_at"])


def live_today(rows: List[Dict[str, Any]], now: Optional[datetime] = None, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Today's (New York date) LIVE figures for the daily caps: realised loss of trades closed today, and the number of
    LIVE trades with an entry today."""
    today = (now or datetime.now(ET)).astimezone(ET).date().isoformat()
    on_today = lambda stamp: datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(ET).date().isoformat() == today  # noqa: E731
    closed = [t for t in closed_trades(rows, "LIVE", config) if on_today(t["closed_at"])]
    net = sum(t["pnl_usd"] for t in closed)
    entered = {r["trade_id"] for r in rows if r["mode"] == "LIVE" and r["event_type"] == "ENTRY_REPORTED"
               and on_today(r["payload"]["fill_time"])}
    return {"date_et": today, "realised_loss_usd": round(max(0.0, -net), 2), "net_pnl_closed_today_usd": round(net, 2),
            "trades_today": len(entered)}


def _summary(trades: List[Dict[str, Any]], seed: int = 20261123) -> Dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {"closed_trades": 0}
    pnl = [t["pnl_usd"] for t in trades]
    wins, losses = [p for p in pnl if p > 0], [p for p in pnl if p <= 0]
    equity, peak, dd, streak, worst = 0.0, 0.0, 0.0, 0, 0
    for p in pnl:
        equity += p
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
        streak = streak + 1 if p <= 0 else 0
        worst = max(worst, streak)
    rs = [t["r"] for t in trades if t["r"] is not None]
    out = {"closed_trades": n, "win_rate": round(len(wins) / n, 4), "average_win_usd": round(sum(wins) / len(wins), 2) if wins else None,
           "average_loss_usd": round(sum(losses) / len(losses), 2) if losses else None, "expectancy_usd": round(sum(pnl) / n, 2),
           "expectancy_r": round(sum(rs) / len(rs), 4) if rs else None, "net_pnl_usd": round(sum(pnl), 2),
           "profit_factor": round(sum(wins) / -sum(losses), 3) if losses and sum(losses) < 0 else None,
           "max_drawdown_usd": round(dd, 2), "longest_losing_streak": worst,
           "breach_trades": sum(1 for t in trades if t["breaches"])}
    if n >= MIN_BOOTSTRAP:
        rng = random.Random(seed)
        means = sorted(sum(rng.choice(pnl) for _ in range(n)) / n for _ in range(5000))
        out["expectancy_usd_95ci_bootstrap"] = [round(means[124], 2), round(means[4874], 2)]
    reviewed = [t for t in trades if t.get("reviewed")]
    out["reviewed_trades"] = len(reviewed)
    for k in ("mfe_r", "mae_r"):
        vals = [t[k] for t in reviewed if t.get(k) is not None]
        out[f"average_{k}"] = round(sum(vals) / len(vals), 4) if vals else None
    with_mistake = [t["pnl_usd"] for t in reviewed if t["mistake_tags"]]
    clean = [t["pnl_usd"] for t in reviewed if not t["mistake_tags"]]
    out["mistakes"] = {"trades_with_mistakes": len(with_mistake), "net_pnl_with_mistakes_usd": round(sum(with_mistake), 2),
                       "trades_without_mistakes": len(clean), "net_pnl_without_mistakes_usd": round(sum(clean), 2)}
    out["warning"] = (f"only {n} closed trades: descriptive only" if n < MIN_SAMPLE else
                      "results describe past trades; they are not evidence of an edge")
    return out


def report(rows: List[Dict[str, Any]], mode: str, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    trades = closed_trades(rows, mode, config)
    out = {"mode": mode, "overall": _summary(trades)}
    for key in ("underlying", "structure", "session"):
        groups = defaultdict(list)
        for t in trades:
            groups[t[key]].append(t)
        out[f"by_{key}"] = {k: _summary(v) for k, v in sorted(groups.items())}
    tags = defaultdict(list)
    for t in trades:
        for tag in t["setup_tags"] or ["(none)"]:
            tags[tag].append(t)
    out["by_setup_tag"] = {k: _summary(v) for k, v in sorted(tags.items())}
    conv = defaultdict(list)
    for t in trades:
        conv[str(t.get("conviction") or "not recorded")].append(t)
    out["by_conviction"] = {k: _summary(v) for k, v in sorted(conv.items())}
    out["by_conviction_note"] = "Descriptive: shows whether higher-conviction trades actually did better. Small samples prove nothing"
    counts = defaultdict(lambda: {"trades": 0, "net_pnl_usd": 0.0})
    for t in trades:
        for tag in t.get("mistake_tags", []):
            counts[tag]["trades"] += 1
            counts[tag]["net_pnl_usd"] = round(counts[tag]["net_pnl_usd"] + t["pnl_usd"], 2)
    out["by_mistake_tag"] = dict(sorted(counts.items()))
    return out
