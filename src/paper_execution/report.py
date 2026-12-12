"""Reproducible paper-run report, built only from a verified journal (the journal's checksum tip is the key).

The same journal always gives the same report. Every report carries its run mode and a plain label, so a synthetic
or historical result can never be read as forward evidence. Drawdown is on closed trades; intra-trade excursions are
bounded by each trade's stop and are not reported as a separate series.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from src.paper_execution.journal import Journal

ET = ZoneInfo("America/New_York")

LABELS = {
    "SYNTHETIC": "SYNTHETIC: engineering test on made-up prices. Not evidence of anything.",
    "HISTORICAL_REPLAY": "HISTORICAL DEVELOPMENT REPLAY: a backtest on past data. Not forward evidence.",
    "HISTORICAL_REPRODUCTION": "HISTORICAL REPRODUCTION: re-runs a saved development result to prove equivalence. "
                               "Not new evidence.",
    "FORWARD_OBSERVATION": "UNREGISTERED FORWARD OBSERVATION: forward data without a registration. Not evidence; "
                           "it cannot support any claim.",
    "FORWARD_EOD": "REGISTERED FORWARD PAPER (end-of-day): only sessions collected after registration and after the "
                   "warm-up are evaluated; processed after the close; simulated fills.",
    "FORWARD_LIVE": "REGISTERED FORWARD PAPER (live): bars processed as they arrived; simulated fills.",
}
CATEGORY = {"SYNTHETIC": "synthetic engineering simulation", "HISTORICAL_REPLAY": "historical development",
            "HISTORICAL_REPRODUCTION": "historical reproduction", "FORWARD_OBSERVATION": "unregistered observation",
            "FORWARD_EOD": "registered forward evaluation", "FORWARD_LIVE": "registered forward evaluation"}


def _session(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc).astimezone(ET).date().isoformat()


def _cancellations(rows: list[dict], account: str) -> dict:
    """Entry orders cancelled, by reason (IOC refusals, expired limits, partial remainders, flattens)."""
    entries = {r["event"]["order_id"] for r in rows if r["event"]["type"] == "ORDER_SUBMITTED"
               and r["event"]["account"] == account and not r["event"]["reduce_only"]}
    return dict(Counter(r["event"]["reason"] for r in rows if r["event"]["type"] == "ORDER_CANCELLED"
                        and r["event"]["order_id"] in entries))


def _daily(end_of_day: list, start_cents: int, trades: list[dict]) -> dict:
    """Session P&L from end-of-day balances, with trades and fees, and the end-of-day drawdown."""
    rows, previous, peak, drawdown = [], start_cents, start_cents, 0
    for day, balance in end_of_day:
        day_trades = [t for t in trades if t.get("session") == day and t["exit_kind"] != "OPEN"]
        rows.append({"session": day, "net_cents": balance - previous, "balance_cents": balance,
                     "trades": len(day_trades), "fees_cents": sum(t["fees_cents"] for t in day_trades)})
        previous, peak = balance, max(peak, balance)
        drawdown = max(drawdown, peak - balance)
    return {"sessions": rows, "max_end_of_day_drawdown_cents": drawdown}


def _trades(rows: list[dict], account: str) -> list[dict]:
    orders = {r["event"]["order_id"]: r["event"] for r in rows
              if r["event"]["type"] == "ORDER_SUBMITTED" and r["event"]["account"] == account}
    fills = {}
    for r in rows:
        e = r["event"]
        if e["type"] == "FILL" and e["order_id"] in orders:
            fills.setdefault(e["order_id"], []).append({**e, "at_ms": r["at_ms"]})
    cancels = {r["event"]["order_id"]: r["event"]["reason"] for r in rows if r["event"]["type"] == "ORDER_CANCELLED"}
    trades = []
    for cid, entry in sorted(orders.items(), key=lambda kv: kv[0]):
        if entry["reduce_only"] or cid not in fills:
            continue                                            # exits (reduce-only), or an entry that never filled
        f = dict(fills[cid][0])
        f["quantity"] = sum(x["quantity"] for x in fills[cid])  # partial fills add up (one price per entry here)
        f["fee_cents"] = sum(x["fee_cents"] for x in fills[cid])
        side, qty, tick = entry["side"], f["quantity"], entry["tick_value_cents"]
        stop, target = orders.get(f"{cid}:stop", {}).get("price_ticks"), orders.get(f"{cid}:target", {}).get("price_ticks")
        exit_fill = next((fills[f"{cid}:{role}"][0] | {"role": role} for role in ("stop", "target", "flat")
                          if f"{cid}:{role}" in fills), None)
        trade = {"client_id": cid, "session": _session(f["at_ms"]), "side": side, "quantity": qty,
                 "ordered_quantity": entry["quantity"],
                 "partial": qty < entry["quantity"], "remainder": cancels.get(cid) if qty < entry["quantity"] else None,
                 "entry_intended": entry["price_ticks"],
                 "entry_fill": f["price_ticks"], "entry_at_ms": f["at_ms"], "stop": stop, "target": target,
                 "entry_slippage_ticks": None if entry["price_ticks"] is None else side * (f["price_ticks"] - entry["price_ticks"])}
        fees = f["fee_cents"]
        if exit_fill:
            if exit_fill["quantity"] != qty:
                raise ValueError(f"{cid}: exit quantity {exit_fill['quantity']} differs from the position {qty}")
            fees += exit_fill["fee_cents"]
            gross = side * (exit_fill["price_ticks"] - f["price_ticks"]) * tick * qty
            risk = abs(f["price_ticks"] - stop) * tick * qty if stop is not None else None
            trade.update(exit_kind=exit_fill["role"], exit_tag=exit_fill.get("tag"), exit_fill=exit_fill["price_ticks"],
                         exit_at_ms=exit_fill["at_ms"], gross_cents=gross, fees_cents=fees, net_cents=gross - fees,
                         exit_slippage_ticks=side * (stop - exit_fill["price_ticks"]) if exit_fill["role"] == "stop" else 0,
                         r_multiple=str(Fraction(gross - fees, risk)) if risk else None,
                         r_multiple_float=round((gross - fees) / risk, 4) if risk else None)
        else:
            trade.update(exit_kind="OPEN", fees_cents=fees)
        trades.append(trade)
    return trades


def _stats(trades: list[dict]) -> dict:
    closed = [t for t in trades if t["exit_kind"] != "OPEN"]
    nets = [t["net_cents"] for t in closed]
    rs = [t["r_multiple_float"] for t in closed if t["r_multiple_float"] is not None]
    equity, peak, drawdown = 0, 0, 0
    for net in nets:
        equity += net
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    wins, losses = sum(n > 0 for n in nets), sum(n <= 0 for n in nets)
    gains, pains = sum(n for n in nets if n > 0), -sum(n for n in nets if n < 0)
    return {"trades": len(closed), "open": len(trades) - len(closed), "wins": wins, "losses": losses,
            "win_rate": round(wins / len(closed), 4) if closed else None,
            "net_cents": sum(nets), "fees_cents": sum(t["fees_cents"] for t in trades),
            "expectancy_r": round(sum(rs) / len(rs), 4) if rs else None,
            "profit_factor": round(gains / pains, 4) if pains else None,
            "max_closed_trade_drawdown_cents": drawdown,
            "exits": dict(Counter(t["exit_kind"] for t in closed)),
            "mean_entry_slippage_ticks": round(sum(t["entry_slippage_ticks"] or 0 for t in closed) / len(closed), 4) if closed else None,
            "mean_exit_slippage_ticks": round(sum(t["exit_slippage_ticks"] for t in closed) / len(closed), 4) if closed else None}


def build(journal_path: Path) -> dict:
    journal = Journal(journal_path)
    rows = journal.rows()                                       # verifies the chain; raises if corrupt or torn
    state = journal.state()
    runs = state.get("runs", {})
    modes = {r["mode"] for r in runs.values()}
    if len(modes) != 1:
        raise ValueError(f"a report covers exactly one mode, found {sorted(modes)}")
    mode = modes.pop()
    starts = {r["event"]["run_id"]: r["event"] for r in rows if r["event"]["type"] == "RUN_STARTED"}
    signals = [r["event"] for r in rows if r["event"]["type"] == "SIGNAL"]
    decisions = [r["event"] for r in rows if r["event"]["type"] == "DECISION"]
    arms = {}
    for run_id, start in starts.items():
        for arm in start["arms"]:
            name = arm["account"]
            trades = _trades(rows, name)
            acct = state["accounts"][name]
            roles = (runs[run_id].get("sessions") or {})
            warm = [t["client_id"] for t in trades if roles.get(t["session"]) == "WARMUP"]
            if warm:                                            # a warm-up trade would make the report a lie
                raise ValueError(f"integrity: {name} traded in warm-up sessions: {warm[:3]}")
            arms[name] = {"run_id": run_id, "reward": arm["reward"], "stats": _stats(trades), "trades": trades,
                          "daily": _daily(acct.get("end_of_day", []), acct["starting_balance_cents"], trades),
                          "decisions": dict(Counter("ACCEPTED" if d["accepted"] else "; ".join(d["reasons"]) or "REFUSED"
                                                    for d in decisions if d["account"] == name)),
                          "cancellations": _cancellations(rows, name),
                          "risk_events": dict(Counter(e["rule"] for e in acct.get("risk_events", []))),
                          "halted": acct["halt_reason"], "end_of_day": acct.get("end_of_day", [])}
    report = {"mode": mode, "category": CATEGORY[mode], "label": LABELS[mode],
              "journal": {"rows": len(rows), "tip": rows[-1]["checksum"] if rows else None},
              "runs": {k: {x: v[x] for x in ("strategy", "feed", "profile", "registration", "symbol", "execution")}
                       for k, v in starts.items()},
              "signals": {"traded": sum(1 for s in signals if s["payload"].get("result") not in
                                        ("FILTERED", "WARMUP_NOT_TRADED", "DUPLICATE_IGNORED")),
                          "duplicates_ignored": sum(1 for s in signals if s["payload"].get("result") == "DUPLICATE_IGNORED"),
                          "filtered": sum(1 for s in signals if s["payload"].get("result") == "FILTERED"),
                          "warmup_not_traded": sum(1 for s in signals if s["payload"].get("result") == "WARMUP_NOT_TRADED")},
              "sessions": {run_id: dict(Counter((run.get("sessions") or {}).values())) for run_id, run in runs.items()},
              "arms": arms}
    report["report_sha256"] = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()
    return report
