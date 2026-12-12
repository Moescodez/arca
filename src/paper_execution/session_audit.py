"""Independent per-session audit of the MNQ-C1 forward journals against the frozen protocol. Read-only.

Not part of the engine and not pinned: it checks the engine's output, so it re-derives everything it can from the
journal events, the protocol config and the collector's ledger, and never from the engine's own verdicts. Checks per
run journal:
- header: the RUN_STARTED event names this protocol (group, mode, config and calendar hashes, rules, resting-limit v2
  execution, slippage, warm-up and boundary);
- sessions: the first 20 journalled sessions are WARMUP, and the rest are exactly the evaluation sessions recomputed
  from the collector's ledger (admitted after the boundary, minus sessions the feed refused). All are in the calendar;
- warm-up never traded: no decision or trade dated in a warm-up session;
- trade cap: at most `max_trades_per_session` accepted entries per account and session;
- risk cap: each accepted entry's worst planned risk is at most the frozen risk cap, and its quantity at most
  `max_quantity`;
- entries: every entry order follows an accepted decision with the same client id;
- flat: every trade is closed inside its own session, entered at or after 09:30 ET and exited by the 15:55 flatten
  bar (15:56 ET). No arm ends with an open position;
- costs: every trade's fees are $1.22 a contract per round turn;
- locks: no accepted entry after a day lock (DLL_BREACH, SOFT_DAILY_STOP) on the same day, or after a halt.
`audit_run` is pure (lists in, dict out) so violations can be tested on synthetic events.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, time
from fractions import Fraction
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
DAY_LOCKS = ("DLL_BREACH", "SOFT_DAILY_STOP")
FEE_CENTS_PER_CONTRACT = 122                     # $1.22 a round turn (FORWARD_PROTOCOL execution.fee_usd_round_turn)
ENTRY_FROM, EXIT_BY = time(9, 30), time(15, 56)  # flat_et_minute 955: the 15:55 bar is the last one held


def _et(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, ET)


def expected_evaluation(ledger_rows: list[dict], config: dict, refused: list[str] | None = None) -> list[str]:
    """Evaluation sessions recomputed from the collector's ledger alone, as the protocol defines them."""
    boundary = datetime.fromisoformat(config["evaluation_boundary"])
    mine = [r for r in ledger_rows if r.get("product") == config["product"]]
    refused = set(refused or [])
    days = sorted({r["session"] for r in mine} - refused)
    after = {r["session"] for r in mine if datetime.fromisoformat(r["recorded_at"]) > boundary
             and r["session"] > boundary.astimezone(ET).date().isoformat()}
    return [d for d in days[config["warmup_sessions"]:] if d in after]


def audit_run(rows: list[dict], report: dict, config: dict, run_name: str, *, slip_ticks: int, config_sha256: str,
              calendar: list[str], evaluation: list[str]) -> dict:
    events = [r["event"] for r in rows]
    stamps = [r["at_ms"] for r in rows]
    rules = config["rules"]
    checks: list[dict] = []

    def check(name: str, problems: list, ok_detail: str) -> None:
        checks.append({"check": name, "ok": not problems,
                       "detail": ok_detail if not problems else f"{len(problems)} problem(s): {problems[:5]}"})

    group = config["group"]
    starts = [e for e in events if e["type"] == "RUN_STARTED"]
    h = starts[0] if len(starts) == 1 else {}
    rewards = sorted((t["reward"] for t in config["trials"].values() if t["run"] == run_name), key=Fraction)
    expected = {"run_id": f"{group}:{run_name}", "registration": group, "mode": config["mode"], "symbol": config["symbol"],
                "protocol": config_sha256, "calendar": config["calendar"]["sha256"], "product": config["product"],
                "entry_kind": "LIMIT", "eligible_bars": 5, "flat_minute": 955, "slip": slip_ticks,
                "rules": rules, "warmup": config["warmup_sessions"], "boundary": config["evaluation_boundary"],
                "rewards": rewards}
    feed, ex, rule = h.get("feed", {}), h.get("execution", {}), h.get("evaluation_sessions", {}).get("rule", {})
    got = {"run_id": h.get("run_id"), "registration": h.get("registration"), "mode": h.get("mode"),
           "symbol": h.get("symbol"), "protocol": feed.get("protocol_sha256"), "calendar": feed.get("calendar_sha256"),
           "product": feed.get("product"), "entry_kind": ex.get("entry_kind"), "eligible_bars": ex.get("entry_eligible_bars"),
           "flat_minute": ex.get("flat_et_minute"), "slip": ex.get("slip_ticks"),
           "rules": h.get("policy", {}).get("rules"), "warmup": rule.get("warmup_sessions"),
           "boundary": rule.get("boundary"),
           "rewards": sorted((a["reward"] for a in h.get("arms", [])), key=Fraction) if h else None}
    check("header", ([] if len(starts) == 1 else [f"{len(starts)} RUN_STARTED events"])
          + [k for k in expected if got[k] != expected[k]], "RUN_STARTED matches the protocol")

    roles = {e["session"]: e["role"] for e in events if e["type"] == "SESSION"}
    days = sorted(roles)
    warm = set(days[:config["warmup_sessions"]])
    ev = [d for d in days if roles[d] == "EVALUATION"]
    problems = [f"{d} not in the calendar" for d in days if d not in set(calendar)]
    problems += [f"{d} is {roles[d]}, expected WARMUP" for d in sorted(warm) if roles[d] != "WARMUP"]
    if ev != list(evaluation):
        problems.append(f"evaluation sessions {ev} differ from the ledger's {list(evaluation)}")
    check("sessions", problems, f"{len(warm)} warm-up, {len(ev)} evaluation, all in the calendar and as the ledger says")

    decisions = [(at, e) for at, e in zip(stamps, events) if e["type"] == "DECISION"]
    accepted = [(at, e) for at, e in decisions if e["accepted"]]
    trades = [dict(t, account=acct) for acct, arm in report["arms"].items() for t in arm["trades"]]
    evs = set(ev)
    check("warmup_not_traded", [e["signal_id"] for _, e in decisions if e["signal_id"][:10] not in evs]
          + [t["client_id"] for t in trades if t["session"] not in evs], "no decision or trade outside evaluation sessions")

    per = Counter((e["account"], e["signal_id"][:10]) for _, e in accepted)
    check("max_trades_per_session", [f"{a} {d}: {n}" for (a, d), n in per.items() if n > rules["max_trades_per_session"]],
          f"at most {rules['max_trades_per_session']} accepted entries per account and session")

    check("risk_cap_and_quantity",
          [e["client_id"] for _, e in accepted if e["policy"]["worst_planned_risk"] > rules["risk_cap_usd"] + 1e-9
           or e["policy"]["risk_cap"] > rules["risk_cap_usd"] + 1e-9 or e["quantity"] > rules["max_quantity"]
           or e["quantity"] < 1], f"every accepted entry risks at most ${rules['risk_cap_usd']:.0f} "
                                  f"and at most {rules['max_quantity']} contracts")

    ids = {e["client_id"] for _, e in accepted}
    check("entries_follow_accepted_decisions",
          [e["order_id"] for e in events if e["type"] == "ORDER_SUBMITTED" and not e.get("reduce_only")
           and e["order_id"] not in ids], "every entry order has an accepted decision")

    late = []
    for t in trades:
        if t.get("exit_at_ms") is None:
            late.append(f"{t['client_id']} open")
            continue
        entry, exit_ = _et(t["entry_at_ms"]), _et(t["exit_at_ms"])
        if entry.date().isoformat() != t["session"] or exit_.date().isoformat() != t["session"] \
                or entry.time() < ENTRY_FROM or exit_.time() > EXIT_BY:
            late.append(f"{t['client_id']} {entry:%Y-%m-%d %H:%M}-{exit_:%H:%M} ET")
    late += [f"{a} ends with {arm['stats']['open']} open" for a, arm in report["arms"].items() if arm["stats"]["open"]]
    check("flat_by_close", late, "every trade entered from 09:30 and closed by the 15:55 flatten bar, same session")

    check("fees", [t["client_id"] for t in trades if t["fees_cents"] != FEE_CENTS_PER_CONTRACT * t["quantity"]],
          "fees are $1.22 a contract per round turn on every trade")

    locks = [(at, e) for at, e in zip(stamps, events) if e["type"] == "RISK_EVENT" and e["rule"] in DAY_LOCKS]
    halts = [(at, e) for at, e in zip(stamps, events) if e["type"] == "HALTED"]
    check("no_entries_after_lock_or_halt",
          [e["client_id"] for at, e in accepted
           if any(l["account"] == e["account"] and l["trade_date"] == e["signal_id"][:10] and at > la for la, l in locks)
           or any(x["account"] == e["account"] and at > ha for ha, x in halts)],
          "no accepted entry after a day lock (same day) or a halt")

    sessions = []
    for d in ev:
        day = {"session": d, "arms": {}}
        for acct, arm in report["arms"].items():
            mine = [t for t in arm["trades"] if t["session"] == d]
            dec = [e for _, e in decisions if e["account"] == acct and e["signal_id"][:10] == d]
            day["arms"][acct.rsplit(":", 1)[1]] = {
                "trades": len(mine), "net_usd": sum(t["net_cents"] for t in mine) / 100,
                "r": round(sum(t["r_multiple_float"] for t in mine), 3),
                "accepted": sum(e["accepted"] for e in dec),
                "refused": dict(Counter(r for e in dec if not e["accepted"] for r in e["reasons"])),
                "risk_events": [e["rule"] for e in events if e["type"] == "RISK_EVENT" and e["account"] == acct
                                and e.get("trade_date") == d]}
        sessions.append(day)
    return {"run": run_name, "ok": all(c["ok"] for c in checks), "checks": checks, "sessions": sessions}
