"""Second implementation for C1 paper trades: re-derive every fill and exit from minute bars with the independent
reference model `tests/reference/fill_reference.py` (which imports nothing from Arca), and compare with the journal.

For each closed trade of an arm it takes only the order (side, limit, stop, quantity, submission time) and the bars:
- entry: the resting limit is walked over the eligible minutes after the signal (`resting_entry`);
- target: `floor(reward x risk)` ticks from the actual fill (the registered rule; the reference gives the exact value);
- exit: every price path each minute allows (`resting_fill_minute_outcomes` in the fill minute, then `bracket_outcomes`),
  taking the worst outcome; stops exit through `stop_exit`, targets at the target, and the 15:55 open is `flat_exit`;
- money: `net_cents` with MNQ economics.
It reports matches, field-level mismatches and minutes whose outcome set held more than one outcome (flagged, as the
reference requires). It does not re-derive C1's signals or sizing: those are covered by c1_strategy's reproduction of
the saved development signals and by the policy oracle tests.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fill_reference", ROOT / "tests/reference/fill_reference.py")
ref = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("fill_reference", ref)
_spec.loader.exec_module(ref)
MINUTE_MS = 60_000


def journal_orders(journal: Path, account: str) -> dict[str, dict]:
    """client_id -> {side, limit, quantity, submitted_ms, eligible_minutes} for the account's entry orders."""
    out = {}
    for line in Path(journal).read_text().splitlines():
        row = json.loads(line)
        e = row["event"]
        if e.get("type") == "ORDER_SUBMITTED" and e.get("account") == account and e.get("kind") == "LIMIT" and not e.get("reduce_only"):
            tif = e.get("time_in_force", "BARS:1")
            out[e["order_id"]] = {"side": e["side"], "limit": e["price_ticks"], "quantity": e["quantity"],
                                  "submitted_ms": row["at_ms"], "eligible": int(tif.split(":")[1]) if tif.startswith("BARS:") else 1}
    return out


def check_arm(journal: Path, report: dict, arm: str, *, reward: Fraction, slip: int, bars, flat_minute: int = 955) -> dict:
    """`bars(session)` -> list of (start_ms, et_minute_of_day, open, high, low, close) in ticks, in time order."""
    orders = journal_orders(journal, arm)
    trades = [t for t in report["arms"][arm]["trades"] if t["exit_kind"] != "OPEN"]
    matches, mismatches, ambiguous = 0, [], 0
    for t in trades:
        o = orders.get(t["client_id"])
        if o is None:
            mismatches.append({"trade": t["client_id"], "problem": "no entry order in the journal"})
            continue
        d = o["side"]
        minutes = [m for m in bars(t["session"]) if m[0] >= o["submitted_ms"]]
        got = {}
        entry = kind = None
        for i, m in enumerate(minutes[:o["eligible"]]):
            price, k = ref.resting_entry(ref.Bar(*m[2:]), d, o["limit"], slip)
            if price is not None:
                entry, kind, start = price, k, i
                break
        if entry is None:
            mismatches.append({"trade": t["client_id"], "problem": "reference finds no fill in the eligible minutes"})
            continue
        got["entry_fill"], got["entry_at_ms"] = entry, minutes[start][0]
        risk = d * (entry - t["stop"])
        got["target"] = entry + d * math.floor(reward * risk)
        exit_price = exit_ms = exit_kind = None
        for j, m in enumerate(minutes[start:], start):
            bar = ref.Bar(*m[2:])
            if m[1] >= flat_minute:
                exit_price, exit_ms, exit_kind = ref.flat_exit(bar.open, d, slip), m[0], "flat"
                break
            if j == start:
                outcomes = (ref.bracket_outcomes(bar, d, t["stop"], got["target"]) if kind == "AT_OPEN" else
                            ref.resting_fill_minute_outcomes(bar, d, o["limit"], t["stop"], got["target"]))
            else:
                outcomes = ref.bracket_outcomes(bar, d, t["stop"], got["target"])
            ambiguous += len(outcomes) > 1
            w = ref.worst(outcomes) if outcomes else ref.CONTINUE
            if w == ref.STOP:
                exit_price = ref.stop_exit(bar, d, t["stop"], slip) if (j > start or kind == "AT_OPEN") else t["stop"] - d * slip
                exit_ms, exit_kind = m[0], "stop"
                break
            if w == ref.TARGET:
                exit_price, exit_ms, exit_kind = got["target"], m[0], "target"
                break
        if exit_price is None:
            mismatches.append({"trade": t["client_id"], "problem": "reference finds no exit before the session ends"})
            continue
        got.update(exit_fill=exit_price, exit_at_ms=exit_ms, exit_kind=exit_kind)
        gross, fees, net = ref.net_cents(ref.MNQ, d, entry, exit_price, t["quantity"])
        got.update(gross_cents=gross, fees_cents=fees, net_cents=net)
        diff = {k: [t[k], v] for k, v in got.items() if t.get(k) != v}
        if diff:
            mismatches.append({"trade": t["client_id"], "diff": diff})
        else:
            matches += 1
    return {"arm": arm, "trades": len(trades), "matches": matches, "mismatches": mismatches,
            "ambiguous_minutes": ambiguous, "verdict": "MATCH" if not mismatches and matches == len(trades) else "MISMATCH"}
