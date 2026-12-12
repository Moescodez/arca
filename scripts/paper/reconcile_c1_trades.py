#!/usr/bin/env python3
"""MNQ-C1 trade reconciliation through the paper system: original IOC policy, then resting-limit v2.

Owner-approved 2026-11-10 ("Complete C1 paper-trading readiness", phase 2): use the existing authorised development
artifacts to reconcile the 115 saved trades. The admitted MNQ development snapshot (hash-checked through its binding,
already consumed) is streamed through the whole paper stack: `C1Strategy` -> `C1DecisionPolicy` -> `AccountController`
-> `FakeVenue` -> journal -> report. No frozen file is edited, nothing is registered, no other data is read.

Runs (HISTORICAL_REPRODUCTION journals, one per run, under reports/paper/c1_trade_reconciliation_v3/. v1 and v2 are
the same reconciliation on earlier sources, labelled HISTORICAL_REPLAY before that category existed; kept, identical
trades and figures):
  ioc_slip{1,3}       entry_kind IOC: the frozen execute() policy. Must equal the saved trades and decisions.
  v2fills_slip{1,3}   resting-limit v2 fills (limit eligible one 5-minute bar), frozen decision rules unchanged.
  v2_slip{1,3}        v2 fills plus v2's same-bar re-entry rule: the complete replay_resting_limit_v2 model.
The v2 runs are compared with the IOC runs signal by signal, and every difference is attributed.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/reconcile_c1_trades.py
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest.replay_engine import MinuteData  # noqa: E402
from src.paper_execution import topstep_rules as tr  # noqa: E402
from src.paper_execution.c1_policy import FROZEN_ENGINE, FROZEN_ENGINE_SHA256, C1DecisionPolicy, C1Rules  # noqa: E402
from src.paper_execution.c1_strategy import C1Strategy  # noqa: E402
from src.paper_execution.report import build  # noqa: E402
from src.paper_execution.runner import PaperRun  # noqa: E402

ET = ZoneInfo("America/New_York")
STUDY = ROOT / "reports/futures/trade_first/micro_extension_v1"
SAVED = STUDY / "results/MNQ/C1"
OUT = ROOT / "reports/paper/c1_trade_reconciliation_v3"
TICK, PV, FEE = 0.25, 2.0, 1.22
RUNS = {"ioc": dict(entry_kind="IOC", eligible=1, block=False),
        "v2fills": dict(entry_kind="LIMIT", eligible=5, block=False),
        "v2": dict(entry_kind="LIMIT", eligible=5, block=True)}
REASON = {"stop": {"STOP": "STOP", "GAP_STOP": "GAP_STOP", "STOP_ASSUMED_FIRST": "STOP",
                   "EXIT_IN_FILL_MINUTE": "STOP"}, "target": "TARGET_2R", "flat": "FORCED_FLAT_1555"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def iso(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc).astimezone(ET).isoformat()


def environment() -> dict:
    return {"python": platform.python_version(), "machine": platform.machine(), "system": platform.system(),
            "pandas": pd.__version__, "numpy": np.__version__}


def replay(data: MinuteData, binding: dict, name: str, slip: int, spec: dict) -> Path:
    out = OUT / f"{name}_slip{slip}"
    if out.exists():
        raise SystemExit(f"refused: {out} exists; this reconciliation is recorded once")
    out.mkdir(parents=True)
    evaluation = binding["evaluation_sessions"]
    policy = C1DecisionPolicy(tick=TICK, point_value=PV, fee=FEE, roll_sessions=binding["roll_sessions"],
                              rules=C1Rules(same_bar_reentry_block=spec["block"]))
    run = PaperRun(run_id=f"C1-RECON-{name}-slip{slip}", mode="HISTORICAL_REPRODUCTION",
                   strategy=C1Strategy(binding["scheduled_sessions"], evaluation_sessions=evaluation),
                   strategy_config={"id": "C1", "source": "trade_first v1 config C1"}, symbol="MNQ",
                   journal_path=out / "journal.jsonl", calendar=tr.Calendar(binding["calendar_source"]),
                   kill_path=out / "KILL-not-used", rewards=[2], slip_ticks=slip, entry_eligible_bars=spec["eligible"],
                   flat_et_minute=955, evaluation_sessions=evaluation, policy=policy, entry_kind=spec["entry_kind"],
                   feed={"kind": "development_snapshot", "snapshot": binding["snapshot"], "sha256": binding["sha256"],
                         "approval": "owner 2026-11-10, C1 paper readiness phase 2 (reconciliation)"})
    run.run(data)
    report = build(run.journal.path)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    return out


def outcomes(out: Path) -> dict:
    """signal_id -> what the arm did: FILLED with the trade, or the refusal/cancellation reason."""
    report = json.loads((out / "report.json").read_text())
    arm = next(iter(report["arms"].values()))
    rows = [json.loads(line)["event"] for line in (out / "journal.jsonl").read_text().splitlines()]
    cancelled = {e["order_id"]: e["reason"] for e in rows if e["type"] == "ORDER_CANCELLED"}   # entry ids are client ids
    trades = {t["client_id"]: t for t in arm["trades"]}
    result = {}
    for e in rows:
        if e["type"] != "DECISION":
            continue
        sid = e["signal_id"]
        if not e["accepted"]:
            result[sid] = {"disposition": e["reasons"][0], "policy": e.get("policy")}
        elif e["client_id"] in trades:
            result[sid] = {"disposition": "FILLED", "trade": trades[e["client_id"]], "policy": e.get("policy")}
        else:
            result[sid] = {"disposition": cancelled.get(e["client_id"], "NOT_FILLED"), "policy": e.get("policy")}
    return {"report": report, "arm": arm, "by_signal": result}


def as_frozen(t: dict, session: str, slip: int) -> dict:
    side, qty = t["side"], t["quantity"]
    entry, stop, exit_ = t["entry_fill"] * TICK, t["stop"] * TICK, t["exit_fill"] * TICK
    kind = REASON[t["exit_kind"]]
    reason = kind[t["exit_tag"]] if isinstance(kind, dict) else kind
    gross = side * (exit_ - entry) * PV * qty
    return {"session": session, "direction": side, "entry_time": iso(t["entry_at_ms"]), "exit_time": iso(t["exit_at_ms"]),
            "entry": entry, "initial_stop": stop, "target": t["target"] * TICK, "exit": exit_, "exit_reason": reason,
            "quantity": qty, "gross_pnl": gross, "fees": FEE * qty, "net_pnl": gross - FEE * qty,
            "initial_risk_usd": (side * (entry - stop) + slip * TICK) * PV * qty + FEE * qty}


def reproduce(slip: int, run: dict) -> dict:
    saved_trades = pd.read_csv(SAVED / f"slip{slip}/trades.csv", float_precision="round_trip").to_dict("records")
    saved_dec = pd.read_csv(SAVED / f"slip{slip}/decisions.csv", float_precision="round_trip").to_dict("records")
    fields = ["session", "direction", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit",
              "exit_reason", "quantity", "gross_pnl", "fees", "net_pnl"]
    by = run["by_signal"]
    trade_mismatch, decision_mismatch, sizing_mismatch = [], [], []
    for s in saved_trades:
        sid = f"{s['session']}:{s['signal_time']}"
        mine = by.get(sid)
        if not mine or mine["disposition"] != "FILLED":
            trade_mismatch.append({"signal": sid, "paper": mine and mine["disposition"]})
            continue
        f = as_frozen(mine["trade"], s["session"], slip)
        diff = {k: [f[k], s[k]] for k in fields if f[k] != s[k]}
        if abs(f["initial_risk_usd"] - s["initial_risk_usd"]) > 1e-9:
            diff["initial_risk_usd"] = [f["initial_risk_usd"], s["initial_risk_usd"]]
        if diff:
            trade_mismatch.append({"signal": sid, "diff": diff})
    for d in saved_dec:
        sid = f"{d['session']}:{d['signal_time']}"
        mine = by.get(sid)
        if not mine or mine["disposition"] != d["disposition"]:
            decision_mismatch.append({"signal": sid, "paper": mine and mine["disposition"], "saved": d["disposition"]})
            continue
        if d["planned_quantity"] == d["planned_quantity"]:          # sizing was reached in the frozen run
            p = mine["policy"] or {}
            if p.get("planned_quantity") != int(d["planned_quantity"]) or p.get("risk_cap") != d["risk_cap"] \
                    or abs(p.get("worst_planned_risk", 0) - d["worst_planned_risk"]) > 1e-9:
                sizing_mismatch.append({"signal": sid, "paper": [p.get("planned_quantity"), p.get("risk_cap")],
                                        "saved": [d["planned_quantity"], d["risk_cap"]]})
    extra = sorted(set(by) - {f"{d['session']}:{d['signal_time']}" for d in saved_dec})
    metrics = json.loads((SAVED / f"slip{slip}/metrics.json").read_text())
    stats = run["arm"]["stats"]
    return {"trades_saved": len(saved_trades), "trades_paper": stats["trades"],
            "net_saved_usd": round(metrics["net_profit"], 2), "net_paper_usd": stats["net_cents"] / 100,
            "decisions_saved": len(saved_dec), "decisions_paper": len(by), "decisions_not_in_saved": extra,
            "dispositions_paper": dict(Counter(v["disposition"] for v in by.values())),
            "trade_mismatches": trade_mismatch, "decision_mismatches": decision_mismatch,
            "sizing_mismatches": sizing_mismatch,
            "verdict": "EXACT" if not (trade_mismatch or decision_mismatch or sizing_mismatch or extra)
            and stats["trades"] == len(saved_trades) else "MISMATCH"}


def attribute(base: dict, other: dict) -> dict:
    """Signal by signal: why `other` (a v2 run) differs from `base` (the IOC run)."""
    rows, totals, net = [], Counter(), Counter()
    first_divergence = None
    for sid in sorted(set(base["by_signal"]) | set(other["by_signal"])):
        a, b = base["by_signal"].get(sid), other["by_signal"].get(sid)
        ta, tb = a and a.get("trade"), b and b.get("trade")
        na, nb = (ta or {}).get("net_cents", 0), (tb or {}).get("net_cents", 0)
        if ta and tb:
            keys = ("entry_at_ms", "entry_fill", "quantity", "stop", "target", "exit_fill", "exit_at_ms")
            if all(ta[k] == tb[k] for k in keys):
                totals["identical"] += 1
                continue
            cause = ("entry_timing" if ta["entry_at_ms"] != tb["entry_at_ms"] else
                     "entry_price" if ta["entry_fill"] != tb["entry_fill"] else
                     "sizing" if ta["quantity"] != tb["quantity"] else "exit")
        elif ta or tb:
            reason = (b if ta else a)["disposition"]
            cause = {"SAME_BAR_REENTRY_BLOCKED": "same_bar_reentry_rule", "LIMIT_EXPIRED": "cancellation_limit_expired",
                     "IOC_PRICE_LIMIT_NOT_FILLED": "cancellation_ioc_limit", "GAP_INVALIDATED_STOP": "cancellation_gap",
                     }.get(reason, f"knock_on_{reason.lower()}")
        else:
            if a["disposition"] == b["disposition"]:
                totals["identical"] += 1
                continue
            cause = "refusal_reason_changed"
        first_divergence = first_divergence or sid
        totals[cause] += 1
        net[cause] += nb - na
        rows.append({"signal": sid, "cause": cause, "base": a and a["disposition"], "other": b and b["disposition"],
                     "net_base_usd": na / 100, "net_other_usd": nb / 100})
    sa, sb = base["arm"]["stats"], other["arm"]["stats"]
    return {"counts": dict(totals), "net_change_usd_by_cause": {k: v / 100 for k, v in net.items()},
            "net_base_usd": sa["net_cents"] / 100, "net_other_usd": sb["net_cents"] / 100,
            "trades_base": sa["trades"], "trades_other": sb["trades"],
            "fees_base_usd": sa["fees_cents"] / 100, "fees_other_usd": sb["fees_cents"] / 100,
            "first_divergence": first_divergence, "differences": rows}


def main() -> int:
    binding = json.loads((STUDY / "DATA_BINDINGS.json").read_text())["MNQ"]
    snapshot = ROOT / binding["snapshot"]
    if sha(snapshot) != binding["sha256"]:
        raise SystemExit("snapshot hash mismatch: refusing")
    if sha(ROOT / FROZEN_ENGINE) != FROZEN_ENGINE_SHA256:
        raise SystemExit("frozen engine hash mismatch: refusing")
    frame = pd.read_pickle(snapshot)
    data = MinuteData(frame)
    # Causal roll rule (forward use) against the binding's list: first admitted session on a new contract.
    firsts = frame.groupby("session_end_date", sort=True).selected_contract.first()
    derived = [str(day) for prev, (day, c) in zip(firsts.shift(1), firsts.items()) if prev == prev and c != prev]
    result = {"approval": "owner 2026-11-10: C1 paper readiness, phase 2", "environment": environment(),
              "snapshot_sha256": binding["sha256"], "frozen_engine_sha256": FROZEN_ENGINE_SHA256,
              "roll_sessions": {"binding": binding["roll_sessions"], "derived_causally": derived,
                                "equal": derived == binding["roll_sessions"]},
              "sources": {p: sha(ROOT / p) for p in ("src/paper_execution/c1_strategy.py", "src/paper_execution/c1_policy.py",
                                                     "src/paper_execution/runner.py", "src/paper_execution/controller.py",
                                                     "src/paper_execution/fake_adapter.py", "src/paper_execution/ledger.py",
                                                     "src/paper_execution/report.py", "src/paper_execution/journal.py",
                                                     "scripts/paper/reconcile_c1_trades.py")},
              "runs": {}, "reproduction": {}, "attribution": {}}
    for slip in (1, 3):
        loaded = {}
        for name, spec in RUNS.items():
            out = replay(data, binding, name, slip, spec)
            loaded[name] = outcomes(out)
            result["runs"][f"{name}_slip{slip}"] = {"journal": str(out.relative_to(ROOT) / "journal.jsonl"),
                                                    "journal_sha256": sha(out / "journal.jsonl"),
                                                    "report_sha256": loaded[name]["report"]["report_sha256"],
                                                    "stats": loaded[name]["arm"]["stats"]}
            print(name, slip, loaded[name]["arm"]["stats"]["trades"], loaded[name]["arm"]["stats"]["net_cents"] / 100, flush=True)
        result["reproduction"][f"slip{slip}"] = reproduce(slip, loaded["ioc"])
        result["attribution"][f"slip{slip}"] = {"v2fills_vs_ioc": attribute(loaded["ioc"], loaded["v2fills"]),
                                                "v2_vs_v2fills": attribute(loaded["v2fills"], loaded["v2"]),
                                                "v2_vs_ioc": attribute(loaded["ioc"], loaded["v2"])}
    (OUT / "RESULT.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
    summary = {k: {x: v[x] for x in ("verdict", "trades_saved", "trades_paper", "net_saved_usd", "net_paper_usd")}
               for k, v in result["reproduction"].items()}
    print(json.dumps({"reproduction": summary, "roll_equal": result["roll_sessions"]["equal"],
                      "attribution": {s: {k: {x: v[x] for x in ("counts", "net_change_usd_by_cause", "net_other_usd")}
                                          for k, v in a.items()} for s, a in result["attribution"].items()}}, indent=1))
    return 0 if all(v["verdict"] == "EXACT" for v in result["reproduction"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
