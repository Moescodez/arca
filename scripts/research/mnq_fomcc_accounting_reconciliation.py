"""TF-MNQ-FOMCC-v1 accounting reconciliation: reported gross, costs and net against the fill journals.

Reads only the four run journals and the saved RESULT / DEPENDENCE_CHECK / INDEPENDENT_CHECK files. Opens no
price data, reruns nothing and changes no evidence. Writes ACCOUNTING_RECONCILIATION.json beside them.

Fill model being reconciled (src/paper_execution/fake_adapter.py, slip s ticks per run):
  entry LIMIT marketable at the open -> min(open + s, limit) "AT_OPEN"; otherwise the limit "THROUGH" (no slippage);
  forced flat -> open - s; stop -> stop - s.  Fees: $0.61 a side.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc_accounting_reconciliation.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/mnq_fomcc_v1"
TICK_CENTS = 50
FEE_RT_CENTS = 122
RUNS = {"PRIMARY": ("e_even_s1", 1), "STRESS": ("e_even_s3", 3), "CONTROL": ("e_odd_s1", 1), "ALL": ("e_all_s1", 1)}
ROLE_KEY = {"PRIMARY": "TF-MNQ-FOMCC-v1-PRIMARY", "STRESS": "TF-MNQ-FOMCC-v1-STRESS",
            "CONTROL": "TF-MNQ-FOMCC-v1-CONTROL", "ALL": "TF-MNQ-FOMCC-v1-ALL"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def trades(run: str) -> list[dict]:
    path = OUT / "run" / run / "journal.jsonl"
    orders, fills = {}, []
    with path.open() as handle:
        for line in handle:
            e = json.loads(line)["event"]
            if e["type"] == "ORDER_SUBMITTED":
                orders[e["order_id"]] = e
            elif e["type"] == "FILL":
                fills.append(e)
    out, entry = [], None
    for f in fills:
        o = orders[f["order_id"]]
        if o["side"] == 1 and not o["reduce_only"]:
            if entry is not None:
                raise SystemExit(f"{run}: two entries without an exit")
            entry = (f, o)
            continue
        ef, eo = entry
        stop = orders[eo["order_id"] + ":stop"]
        out.append({"session": eo["order_id"].split(":R50:")[1][:10], "limit": eo["price_ticks"],
                    "entry": ef["price_ticks"], "entry_tag": ef["tag"], "exit": f["price_ticks"], "exit_tag": f["tag"],
                    "exit_kind": o["kind"], "stop": stop["price_ticks"], "qty": ef["quantity"],
                    "fees_cents": ef["fee_cents"] + f["fee_cents"]})
        entry = None
    if entry is not None:
        raise SystemExit(f"{run}: open position at the end")
    return out


def entry_slippage_bounds(t: dict, s: int, paired: dict | None) -> tuple[int, int]:
    """Ticks paid above the open on the entry. THROUGH: 0. AT_OPEN below the limit: exactly s.
    AT_OPEN at the limit: limit - open, where open lies in [limit - s, limit]; a paired run with a different s can pin it."""
    if t["entry_tag"] == "THROUGH":
        return 0, 0
    if t["entry"] < t["limit"]:
        return s, s
    if paired is not None and paired["entry_tag"] == "AT_OPEN" and paired["entry"] < paired["limit"]:
        open_ = paired["entry"] - paired["s"]
        return t["limit"] - open_, t["limit"] - open_
    lo, hi = 0, s
    if paired is not None and paired["entry_tag"] == "AT_OPEN" and paired["entry"] == paired["limit"]:
        hi = min(hi, paired["s"])                                      # open >= limit - paired s
    return lo, hi


def main() -> int:
    result_path, dep_path, ind_path = OUT / "run/RESULT.json", OUT / "DEPENDENCE_CHECK.json", OUT / "INDEPENDENT_CHECK.json"
    result, dep, ind = (json.loads(p.read_text()) for p in (result_path, dep_path, ind_path))
    ledgers = {arm: trades(run) for arm, (run, _) in RUNS.items()}
    by_session = {arm: {t["session"]: t for t in rows} for arm, rows in ledgers.items()}
    pair = {"PRIMARY": "STRESS", "STRESS": "PRIMARY"}
    arms, mismatches = {}, []
    for arm, (run, s) in RUNS.items():
        rows = ledgers[arm]
        gross = sum((t["exit"] - t["entry"]) * TICK_CENTS * t["qty"] for t in rows)
        fees = sum(t["fees_cents"] for t in rows)
        net = gross - fees
        stops = [t for t in rows if t["exit_kind"] == "STOP"]
        stop_slip = sorted({t["stop"] - t["exit"] for t in stops})
        lo = hi = 0
        for t in rows:
            other = by_session.get(pair.get(arm, ""), {}).get(t["session"])
            p = None if other is None else {**other, "s": RUNS[pair[arm]][1]}
            a, b = entry_slippage_bounds(t, s, p)
            lo, hi = lo + a, hi + b
        exit_slip_ticks = s * len(rows)
        d = result["descriptive"][ROLE_KEY[arm]]
        e = dep["economics"][arm]
        checks = {"net_vs_RESULT": round(net / 100, 2) == round(d["net_usd"], 2),
                  "fees_vs_RESULT": round(fees / 100, 2) == round(d["fees_usd"], 2),
                  "gross_vs_RESULT_mean_gross": abs(gross / 100 / len(rows) - d["mean_gross_usd"]) < 1e-9,
                  "gross_vs_DEPENDENCE_gross_usd": round(gross / 100, 2) == round(e["gross_usd"], 2),
                  "trades_vs_RESULT": len(rows) == d["trades"]}
        mismatches += [f"{arm}:{k}" for k, ok in checks.items() if not ok]
        r_frozen = [((t["exit"] - t["entry"]) * TICK_CENTS * t["qty"] - t["fees_cents"])
                    / ((abs(t["entry"] - t["stop"]) + s) * TICK_CENTS * t["qty"] + t["fees_cents"]) for t in rows]
        r_rebuild = [((t["exit"] - t["entry"]) * TICK_CENTS * t["qty"] - t["fees_cents"])
                     / ((t["entry"] - t["stop"]) * TICK_CENTS * t["qty"]) for t in rows]
        arms[arm] = {
            "run": run, "slip_ticks": s, "trades": len(rows),
            "ledger": {"gross_after_modelled_slippage_usd": gross / 100, "fees_usd": fees / 100, "net_usd": net / 100,
                       "identity": "net = gross_after_modelled_slippage - fees"},
            "checks": checks,
            "fills": {"entry_THROUGH_at_limit": sum(t["entry_tag"] == "THROUGH" for t in rows),
                      "entry_AT_OPEN": sum(t["entry_tag"] == "AT_OPEN" for t in rows),
                      "entry_AT_OPEN_below_limit": sum(t["entry_tag"] == "AT_OPEN" and t["entry"] < t["limit"] for t in rows),
                      "exit_forced_flat": sum(t["exit_kind"] == "MARKET" for t in rows), "exit_stop": len(stops),
                      "stop_fill_ticks_below_stop": stop_slip},
            "slippage": {"exit_ticks_exact": exit_slip_ticks, "exit_usd_exact": exit_slip_ticks * TICK_CENTS / 100,
                         "entry_ticks_bounds": [lo, hi], "entry_usd_bounds": [lo * TICK_CENTS / 100, hi * TICK_CENTS / 100],
                         "total_usd_bounds": [(exit_slip_ticks + lo) * TICK_CENTS / 100, (exit_slip_ticks + hi) * TICK_CENTS / 100]},
            "gross_before_any_slippage_usd_bounds": [(gross + (exit_slip_ticks + lo) * TICK_CENTS) / 100,
                                                     (gross + (exit_slip_ticks + hi) * TICK_CENTS) / 100],
            "total_modelled_costs_usd_bounds": [(fees + (exit_slip_ticks + lo) * TICK_CENTS) / 100,
                                                (fees + (exit_slip_ticks + hi) * TICK_CENTS) / 100],
            "modelled_cost_per_trade_usd_bounds": [round((fees + (exit_slip_ticks + lo) * TICK_CENTS) / 100 / len(rows), 4),
                                                   round((fees + (exit_slip_ticks + hi) * TICK_CENTS) / 100 / len(rows), 4)],
            "net_if_every_trade_paid_s_ticks_each_side_usd_bounds": [
                (gross + (exit_slip_ticks + lo) * TICK_CENTS - len(rows) * (2 * s * TICK_CENTS + FEE_RT_CENTS)) / 100,
                (gross + (exit_slip_ticks + hi) * TICK_CENTS - len(rows) * (2 * s * TICK_CENTS + FEE_RT_CENTS)) / 100],
            "dependence_check_labels": {"gross_before_slippage_usd": e["gross_before_slippage_usd"],
                                        "slippage_usd_by_spec": e["slippage_usd_by_spec"],
                                        "total_costs_usd": e["total_costs_usd"]},
            "mean_net_r": {"forward_stats_unit": sum(r_frozen) / len(r_frozen), "rebuild_unit": sum(r_rebuild) / len(r_rebuild)},
        }
    p, st = by_session["PRIMARY"], by_session["STRESS"]
    common = sorted(set(p) & set(st))
    exit_extra = [p[k]["exit"] - st[k]["exit"] for k in common]
    entry_extra = [st[k]["entry"] - p[k]["entry"] for k in common]
    h2_rebuilt = (arms["PRIMARY"]["ledger"]["net_usd"] - arms["CONTROL"]["ledger"]["net_usd"]) / result["H2"]["sessions"]
    out = {
        "id": "TF-MNQ-FOMCC-v1",
        "kind": "ACCOUNTING_RECONCILIATION (journals only; no price data, no rerun; does not change the frozen verdict)",
        "frozen_verdict": result["verdict"],
        "inputs": {str(q.relative_to(ROOT)): sha(q) for q in
                   [result_path, dep_path, ind_path] + [OUT / "run" / r / "journal.jsonl" for r, _ in RUNS.values()]},
        "arms": arms,
        "mismatches": mismatches,
        "stress_vs_primary": {"matched_trades": len(common),
                              "exit_extra_ticks_mean": sum(exit_extra) / len(common),
                              "entry_extra_ticks_total": sum(entry_extra),
                              "total_extra_ticks_per_trade": (sum(exit_extra) + sum(entry_extra)) / len(common),
                              "total_extra_usd": (sum(exit_extra) + sum(entry_extra)) * TICK_CENTS / 100},
        "definitions": {
            "gross (RESULT.json, report.json, DEPENDENCE_CHECK gross_usd, RESULT.md)": "fill-to-fill P&L: after every modelled slippage, before fees",
            "DEPENDENCE_CHECK slippage_usd_by_spec": "trades x s ticks x $0.50: the exit slippage only, which is exact. Entry slippage on AT_OPEN fills is not in it",
            "DEPENDENCE_CHECK gross_before_slippage_usd / total_costs_usd": "gross_usd + / fees + slippage_usd_by_spec. Net is unaffected, but 'before slippage' still contains the entry slippage",
            "DEPENDENCE_CHECK slippage_check 2.0 ticks": "exit fills only; entries add a little more in STRESS (see stress_vs_primary)",
            "spec stop_slippage_ticks = 2": "the sizing reserve in the risk cap (kernel K-2), not a fill assumption; stops filled at stop - s",
            "H2 (forward_stats)": "per evaluation session, untraded sessions count 0: (net EVEN - net ODD) / 845 sessions",
            "contrast (RESULT.json, DEPENDENCE_CHECK)": "per trade: mean net EVEN - mean net ODD",
            "R, forward_stats (H1)": "net / ((|fill - stop| + s ticks) x $0.50 + fees)",
            "R, dependence rebuild": "net / (|fill - stop| x $0.50 per tick)",
            "INDEPENDENT_CHECK": "frictionless 09:31 -> 15:55 close move per session, no stop, no fills: a different quantity, not a rebuild",
        },
        "h2_rebuilt_usd_per_session": h2_rebuilt,
        "h2_reported_usd_per_session": result["H2"]["mean_diff_cents"] / 100,
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
    target = OUT / "ACCOUNTING_RECONCILIATION.json"
    if target.exists():
        raise SystemExit(f"refused: {target.name} exists; it is written once")
    target.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: out[k] for k in ("mismatches", "stress_vs_primary", "h2_rebuilt_usd_per_session",
                                           "h2_reported_usd_per_session")}, indent=1))
    for arm, a in arms.items():
        print(arm, json.dumps({k: a[k] for k in ("ledger", "fills", "slippage", "gross_before_any_slippage_usd_bounds",
                                                  "total_modelled_costs_usd_bounds", "modelled_cost_per_trade_usd_bounds",
                                                  "net_if_every_trade_paid_s_ticks_each_side_usd_bounds", "mean_net_r")}))
    print("sha256", sha(target))
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
