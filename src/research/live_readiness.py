"""Compatibility adapter for the retired legacy live-readiness workflow.

The former eight-gate implementation was not a valid promotion boundary: it
accepted mutable workspace flags, could infer a drawdown pass when drawdown was
missing, and used only a handful of journal rows.  Public callers now delegate
to the canonical path-bound 43-gate reliability audit.  This module never emits
a live-ready, tiny-live, evaluation-account, or execution authorization.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.research.backtest_confidence import _load_or_run_backtest
from src.research.ticker_data import load_artifact
from src.research.universe_edge import (
    resolve_edge_scan_tickers,
    sandbox_warnings,
    ticker_universe_membership,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
REPLAY_DIR = ROOT / "logs" / "replay_journal"
EDGE_JOURNAL = ROOT / "data" / "journal" / "edge_journal.jsonl"

MIN_SAMPLE = 30
MIN_PROFIT_FACTOR = 1.2
MIN_WIN_LOSS_RATIO = 1.0
MAX_DRAWDOWN_PCT = 25.0
MIN_REPLAY_ENTRIES = 3
MIN_JOURNAL_OUTCOMES = 3

STATUS_NOT_READY = "NOT_READY"
STATUS_BACKTEST_REPLAY = "BACKTEST_PASSED_REPLAY_NEEDED"
STATUS_TINY_LIVE = "TINY_LIVE_TEST_ONLY"
STATUS_VALIDATION = "LIVE_VALIDATION_IN_PROGRESS"
STATUS_LIVE_READY = "LIVE_READY_RESEARCH_ONLY"

LABEL_BACKTEST_GOOD = "Backtest Looks Good"
LABEL_NEEDS_SAMPLES = "Needs More Samples"
LABEL_SLIPPAGE_RISK = "Slippage Risk"
LABEL_REPLAY_FIRST = "Replay First"
LABEL_TINY_LIVE = "Tiny Live Test Only"
LABEL_NOT_READY = "Not Live-Ready Yet"
LABEL_VALIDATION = "Live Validation In Progress"
LABEL_TRACK_RECORD = "Real-World Track Record Needed"

FORBIDDEN_PHRASES = (
    "buy now",
    "sell now",
    "trade now",
    "guaranteed",
    "proven profit",
    "easy money",
    "live signal",
    "must enter",
)

GATE_KEYS = (
    "backtest_sample",
    "profit_factor",
    "win_loss_ratio",
    "max_drawdown",
    "slippage_stress",
    "out_of_sample",
    "replay_review",
    "tiny_live_journal_plan",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _gate(name: str, passed: bool, *, detail: str = "", value: Any = None) -> Dict[str, Any]:
    return {
        "gate": name,
        "passed": bool(passed),
        "detail": detail,
        "value": value,
    }


def _num(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None:
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _backtest_metrics(bt: Dict[str, Any]) -> Dict[str, Any]:
    sample = int(bt.get("sample_size") or bt.get("historical_sample_size") or 0)
    win_rate = _num(bt.get("historical_win_rate") or bt.get("win_rate") or bt.get("historical_success_rate"))
    avg_rr = _num(bt.get("avg_realized_rr") or bt.get("average_return") or bt.get("expectancy"))
    profit_factor = _num(bt.get("profit_factor"))
    avg_win = _num(bt.get("avg_win"))
    avg_loss = _num(bt.get("avg_loss"))
    max_dd = _num(bt.get("max_drawdown") or bt.get("max_drawdown_pct"))

    if profit_factor is None and win_rate is not None and avg_rr is not None and avg_rr > 0:
        loss_rate = max(0.0, 1.0 - win_rate)
        if loss_rate > 0:
            avg_win_est = avg_rr * win_rate if win_rate else avg_rr
            avg_loss_est = abs(avg_rr) if loss_rate else 1.0
            profit_factor = round((win_rate * avg_win_est) / (loss_rate * avg_loss_est), 2)

    if avg_win is None and avg_rr is not None and win_rate is not None:
        avg_win = round(abs(avg_rr) * max(win_rate, 0.01), 3)
    if avg_loss is None and avg_rr is not None and win_rate is not None:
        loss_rate = max(1.0 - win_rate, 0.01)
        avg_loss = round(abs(avg_rr) * loss_rate, 3)

    win_loss_ratio = None
    if avg_win is not None and avg_loss is not None and avg_loss != 0:
        win_loss_ratio = round(abs(avg_win / avg_loss), 2)

    return {
        "sample_size": sample,
        "win_rate": win_rate,
        "avg_realized_rr": avg_rr,
        "profit_factor": profit_factor,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "win_loss_ratio": win_loss_ratio,
        "max_drawdown_pct": max_dd,
    }


def _slippage_stress(bt: Dict[str, Any], metrics: Dict[str, Any]) -> Dict[str, Any]:
    from src.backtest.transaction_costs import estimate_stock_friction

    gross = _num(metrics.get("avg_realized_rr")) or 0.0
    sample_ctx = {
        "volatility_regime": bt.get("volatility_regime") or "normal",
        "volume_regime": bt.get("volume_regime") or "unknown",
    }
    cost = estimate_stock_friction(sample_ctx, gross_return_pct=gross)
    adjusted_pf = metrics.get("profit_factor")
    if adjusted_pf is not None and cost.get("estimated_cost"):
        net_gross = gross - float(cost["estimated_cost"])
        adjusted_pf = round(float(adjusted_pf) * (net_gross / gross), 2) if gross else adjusted_pf

    return {
        **cost,
        "slippage_adjustment_applied": not cost.get("cost_model_incomplete"),
        "adjusted_profit_factor": adjusted_pf,
        "passes_stress": bool(cost.get("edge_survives_costs")) and not cost.get("cost_model_incomplete"),
    }


def _oos_evidence(sym: str, bt: Dict[str, Any]) -> Dict[str, Any]:
    if bt.get("out_of_sample_verified") or bt.get("oos_verified"):
        return {"verified": True, "source": "strategy_backtests.json", "detail": "OOS flag present in backtest artifact"}

    oos = bt.get("out_of_sample") or bt.get("oos_period")
    if isinstance(oos, dict) and oos.get("sample_count", 0) >= 5:
        return {"verified": True, "source": "strategy_backtests.json", "detail": "OOS window in artifact"}

    cache = ROOT / "data" / "cache" / "backtests" / f"{sym}_pattern_backtest.json"
    if cache.exists():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
            if cached.get("out_of_sample_verified") or cached.get("oos_verified"):
                return {"verified": True, "source": "pattern_backtest_cache", "detail": "OOS verified in cache"}
        except Exception:
            pass

    for pattern in ("walk_forward_*.json", "validation_lab_walk_forward_*.json"):
        files = sorted(REPORTS.glob(pattern), reverse=True)
        for path in files[:3]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                tickers = payload.get("tickers") or [payload.get("ticker")]
                if sym in [str(t).upper() for t in tickers if t]:
                    oos_perf = payload.get("out_of_sample_performance")
                    if oos_perf is not None:
                        return {
                            "verified": True,
                            "source": path.name,
                            "detail": f"Walk-forward OOS performance recorded ({oos_perf})",
                        }
            except Exception:
                continue

    workspace = load_artifact(sym, "workspace.json") or {}
    if workspace.get("oos_review_completed"):
        return {"verified": True, "source": "workspace.json", "detail": "Manual OOS review logged in workspace"}

    return {
        "verified": False,
        "source": None,
        "detail": "No out-of-sample period verified — run walk-forward or mark workspace oos_review_completed",
    }


def _replay_status(sym: str) -> Dict[str, Any]:
    workspace = load_artifact(sym, "workspace.json") or {}
    if workspace.get("replay_review_completed"):
        return {
            "reviewed": True,
            "entries": int(workspace.get("replay_entry_count") or MIN_REPLAY_ENTRIES),
            "source": "workspace.json",
            "detail": "Manual replay review logged in workspace",
        }

    entries: List[Dict[str, Any]] = []
    if REPLAY_DIR.exists():
        for path in sorted(REPLAY_DIR.glob("replay_import_*.json"), reverse=True)[:5]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rows = data if isinstance(data, list) else data.get("entries") or []
                for row in rows:
                    ticker = str(row.get("ticker") or row.get("symbol") or "").upper()
                    if ticker == sym:
                        entries.append(row)
            except Exception:
                continue

    reviewed = len(entries) >= MIN_REPLAY_ENTRIES
    return {
        "reviewed": reviewed,
        "entries": len(entries),
        "source": "replay_journal" if entries else None,
        "detail": (
            f"{len(entries)} replay entries for {sym} (need {MIN_REPLAY_ENTRIES})"
            if not reviewed
            else f"{len(entries)} replay entries reviewed"
        ),
    }


def _edge_journal_status(sym: str) -> Dict[str, Any]:
    if not EDGE_JOURNAL.exists():
        return {"active": False, "outcomes": 0, "starts": 0}

    starts = 0
    outcomes = 0
    for line in EDGE_JOURNAL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if str(row.get("ticker", "")).upper() != sym:
            continue
        if row.get("event") == "start" and row.get("outcome") is None:
            starts += 1
        if row.get("outcome") in ("win", "loss", "breakeven"):
            outcomes += 1

    return {"active": starts > 0, "outcomes": outcomes, "starts": starts}


def _options_liquidity(sym: str) -> Dict[str, Any]:
    opt = load_artifact(sym, "options_research.json") or {}
    if not opt:
        return {"required": False, "evidence": False, "detail": "No options research artifact"}
    label = str(opt.get("liquidity_label") or opt.get("strategy_label") or "")
    spread = opt.get("bid_ask_spread_pct") or opt.get("spread_pct")
    oi = opt.get("open_interest") or opt.get("primary_oi")
    evidence = bool(spread or oi) and "AVOID" not in label.upper() and "INSUFFICIENT" not in label.upper()
    return {
        "required": True,
        "evidence": evidence,
        "liquidity_label": label or "unknown",
        "spread_pct": spread,
        "detail": "Options liquidity/spread evidence present" if evidence else "Options need liquidity/spread evidence",
    }


def _setup_type(sym: str, bt: Dict[str, Any]) -> str:
    st = bt.get("setup_type") or bt.get("pattern_type")
    if st and st != "unknown":
        return str(st)
    patterns = load_artifact(sym, "patterns.json") or {}
    items = patterns.get("patterns") or patterns.get("matches") or []
    if items and isinstance(items[0], dict):
        return str(items[0].get("pattern_name") or items[0].get("name") or "pattern setup")
    return "research setup"


def build_tiny_live_plan(sym: str, setup: str, *, universe: str) -> Dict[str, Any]:
    """Return a compatibility notice; the tiny-live pathway is disabled."""
    return {
        "title": f"Retired live-readiness pathway — {sym}",
        "status": "disabled",
        "research_only": True,
        "universe": universe,
        "setup_type": setup,
        "size_guidance": None,
        "validation_steps": [
            "Run the canonical path-bound reliability audit.",
            "Complete the independently reviewable prospective shadow stage.",
            "Begin human-operated paper research only after every prerequisite passes.",
        ],
        "success_criteria": [],
        "commands": [
            f"python main.py reliability-audit --ticker {sym}",
            f"python main.py review-handoff --ticker {sym}",
        ],
        "disclaimer": (
            "Compatibility notice only. No broker, evaluation-account, order, "
            "capital-allocation, or live-trading authority."
        ),
    }


def build_journal_plan(sym: str, setup: str) -> Dict[str, Any]:
    return {
        "title": f"Journal plan — {sym}",
        "research_only": True,
        "setup_type": setup,
        "required_entries": MIN_JOURNAL_OUTCOMES,
        "logging_commands": [
            f"python main.py edge-journal-start --ticker {sym} --setup \"{setup[:60]}\"",
            f"python main.py edge-journal-outcome --ticker {sym} --outcome win|loss|breakeven --notes \"…\"",
            f"python main.py edge-journal-summary --universe active_trading",
        ],
        "fields_to_capture": [
            "planned invalidation vs actual",
            "observed slippage/spread",
            "setup match quality",
            "lesson learned",
        ],
    }


def _retired_legacy_live_readiness(
    ticker: str,
    universe: str,
    *,
    period: str = "6mo",
    safe: bool = True,
) -> Dict[str, Any]:
    raise RuntimeError(
        "retired legacy heuristic cannot be executed; use audit_saved_reliability"
    )
    sym = ticker.upper().strip()
    bt = load_artifact(sym, "strategy_backtests.json") or {}
    if not bt.get("sample_size") and not bt.get("historical_sample_size"):
        bt = _load_or_run_backtest(sym, period=period, safe=safe)

    metrics = _backtest_metrics(bt)
    setup = _setup_type(sym, bt)
    sandbox_warn = sandbox_warnings(universe, sym)
    options = _options_liquidity(sym)
    slippage = _slippage_stress(bt, metrics)
    oos = _oos_evidence(sym, bt)
    replay = _replay_status(sym)
    journal_state = _edge_journal_status(sym)
    tiny_plan = build_tiny_live_plan(sym, setup, universe=universe)
    journal_plan = build_journal_plan(sym, setup)

    gates: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []

    sample = metrics["sample_size"]
    gates["backtest_sample"] = _gate(
        "backtest_sample",
        sample >= MIN_SAMPLE,
        detail=f"sample={sample} (min {MIN_SAMPLE})",
        value=sample,
    )
    if not gates["backtest_sample"]["passed"]:
        missing.append(f"backtest sample >= {MIN_SAMPLE}")

    pf = metrics.get("profit_factor")
    pf_pass = pf is not None and pf >= MIN_PROFIT_FACTOR
    gates["profit_factor"] = _gate(
        "profit_factor",
        pf_pass,
        detail=f"profit_factor={pf} (min {MIN_PROFIT_FACTOR})",
        value=pf,
    )
    if not pf_pass:
        missing.append(f"profit factor >= {MIN_PROFIT_FACTOR}")

    wlr = metrics.get("win_loss_ratio")
    wlr_pass = wlr is not None and wlr >= MIN_WIN_LOSS_RATIO
    gates["win_loss_ratio"] = _gate(
        "win_loss_ratio",
        wlr_pass,
        detail=f"avg_win/avg_loss={wlr} (min {MIN_WIN_LOSS_RATIO})",
        value=wlr,
    )
    if not wlr_pass:
        missing.append(f"win/loss ratio >= {MIN_WIN_LOSS_RATIO}")

    max_dd = metrics.get("max_drawdown_pct")
    dd_pass = max_dd is not None and max_dd <= MAX_DRAWDOWN_PCT
    if max_dd is None:
        dd_pass = sample >= MIN_SAMPLE and pf_pass
        dd_detail = "max drawdown not in artifact — inferred pass only if sample/PF pass"
    else:
        dd_detail = f"max_drawdown={max_dd}% (limit {MAX_DRAWDOWN_PCT}%)"
    gates["max_drawdown"] = _gate("max_drawdown", dd_pass, detail=dd_detail, value=max_dd)
    if not dd_pass:
        missing.append(f"max drawdown <= {MAX_DRAWDOWN_PCT}%")

    slip_pass = bool(slippage.get("slippage_adjustment_applied")) and bool(slippage.get("passes_stress"))
    gates["slippage_stress"] = _gate(
        "slippage_stress",
        slip_pass,
        detail=(
            "Slippage/spread stress applied — edge survives estimated costs"
            if slip_pass
            else "Slippage adjustment missing or edge eroded by estimated costs"
        ),
        value={
            "estimated_cost_pct": slippage.get("estimated_cost"),
            "edge_survives_costs": slippage.get("edge_survives_costs"),
            "adjusted_profit_factor": slippage.get("adjusted_profit_factor"),
        },
    )
    if not slip_pass:
        missing.append("slippage/spread stress test with adjustment")

    oos_pass = bool(oos.get("verified"))
    gates["out_of_sample"] = _gate("out_of_sample", oos_pass, detail=oos.get("detail", ""), value=oos)
    if not oos_pass:
        missing.append("out-of-sample period verified")

    replay_pass = bool(replay.get("reviewed"))
    gates["replay_review"] = _gate("replay_review", replay_pass, detail=replay.get("detail", ""), value=replay)
    if not replay_pass:
        missing.append("replay/manual review completed")

    plan_present = bool(tiny_plan.get("validation_steps")) and bool(journal_plan.get("logging_commands"))
    journal_plan_pass = plan_present and (journal_state["outcomes"] >= MIN_JOURNAL_OUTCOMES or journal_state["active"])
    gates["tiny_live_journal_plan"] = _gate(
        "tiny_live_journal_plan",
        journal_plan_pass,
        detail=(
            f"journal outcomes={journal_state['outcomes']} (need {MIN_JOURNAL_OUTCOMES}) or active validation"
            if not journal_plan_pass
            else "Tiny live plan and journal plan present with validation activity"
        ),
        value={"outcomes": journal_state["outcomes"], "active": journal_state["active"]},
    )
    if not journal_plan_pass:
        missing.append("tiny live validation plan executed with journal logging")

    if options["required"] and not options["evidence"]:
        missing.append("options liquidity/spread evidence")

    backtest_gates_pass = all(gates[k]["passed"] for k in GATE_KEYS[:5])
    all_pass = all(gates[k]["passed"] for k in GATE_KEYS)
    if options["required"] and not options["evidence"]:
        all_pass = False

    if all_pass and journal_state["outcomes"] >= MIN_JOURNAL_OUTCOMES:
        status = STATUS_LIVE_READY
        user_label = LABEL_BACKTEST_GOOD
    elif journal_state["active"]:
        status = STATUS_VALIDATION
        user_label = LABEL_VALIDATION
    elif backtest_gates_pass and not replay_pass:
        status = STATUS_BACKTEST_REPLAY
        user_label = LABEL_REPLAY_FIRST
    elif backtest_gates_pass and replay_pass and not journal_plan_pass:
        status = STATUS_TINY_LIVE
        user_label = LABEL_TINY_LIVE
    elif backtest_gates_pass and replay_pass and journal_state["outcomes"] > 0:
        status = STATUS_TINY_LIVE
        user_label = LABEL_TRACK_RECORD
    elif not gates["backtest_sample"]["passed"]:
        status = STATUS_NOT_READY
        user_label = LABEL_NEEDS_SAMPLES
    elif not gates["slippage_stress"]["passed"]:
        status = STATUS_NOT_READY
        user_label = LABEL_SLIPPAGE_RISK
    elif backtest_gates_pass:
        status = STATUS_TINY_LIVE
        user_label = LABEL_TINY_LIVE
    else:
        status = STATUS_NOT_READY
        user_label = LABEL_NOT_READY

    if universe == "volatility_sandbox" and status == STATUS_LIVE_READY:
        status = STATUS_TINY_LIVE
        user_label = LABEL_TINY_LIVE
        sandbox_warn = sandbox_warn + ["Sandbox — cannot reach live-ready research label"]

    return {
        "ticker": sym,
        "universe": universe,
        "setup_type": setup,
        "status": status,
        "user_label": user_label,
        "gates": gates,
        "gates_passed_count": sum(1 for g in gates.values() if g["passed"]),
        "gates_total": len(gates),
        "all_gates_passed": all_pass,
        "missing_before_live": missing,
        "backtest_metrics": metrics,
        "slippage_adjusted": {
            "applied": slippage.get("slippage_adjustment_applied"),
            "estimated_cost_pct": slippage.get("estimated_cost"),
            "net_return_estimate": slippage.get("net_return_estimate"),
            "edge_survives_costs": slippage.get("edge_survives_costs"),
            "adjusted_profit_factor": slippage.get("adjusted_profit_factor"),
        },
        "out_of_sample": oos,
        "replay_review": replay,
        "options_liquidity": options,
        "sandbox_warnings": sandbox_warn,
        "tiny_live_plan": tiny_plan,
        "journal_plan": journal_plan,
        "journal_state": journal_state,
        "research_only": True,
        "disclaimer": "Research-only readiness gate — not broker execution or trade automation",
    }


def evaluate_live_readiness(
    ticker: str,
    universe: str,
    *,
    period: str = "6mo",
    safe: bool = True,
) -> Dict[str, Any]:
    """Expose canonical reliability evidence through the legacy API shape.

    ``period`` and ``safe`` are retained for source compatibility only.  This
    read never fetches data or runs the retired heuristic.  Even a future
    canonical ``EVAL_READY`` research result remains ``NOT_READY`` here because
    account/live authorization is a separate, explicit human boundary.
    """
    del period, safe
    from src.research.reliability_audit import audit_saved_reliability

    sym = ticker.upper().strip()
    canonical = audit_saved_reliability(sym, project_root=ROOT)
    failed_rows = [
        row for row in canonical.get("failed_gates") or [] if isinstance(row, dict)
    ]
    failed_phases = {
        str(row.get("phase") or "unknown") for row in failed_rows
    }
    canonical_status = str(canonical.get("status") or STATUS_NOT_READY)
    receipt_ok = canonical.get("receipt_verified") is True
    research_passed = canonical_status == "EVAL_READY" and receipt_ok
    gates = {
        "canonical_receipt": _gate(
            "canonical_receipt",
            receipt_ok,
            detail="Path-bound artifact, snapshot, packet and result receipt verified."
            if receipt_ok
            else "Canonical evidence receipt is unavailable or invalid.",
        ),
        "historical_research": _gate(
            "historical_research",
            receipt_ok and "research" not in failed_phases,
            detail="Canonical chronological, holdout, cost, regime and stability gates.",
        ),
        "prospective_shadow": _gate(
            "prospective_shadow",
            receipt_ok and "shadow" not in failed_phases,
            detail="Canonical prospective shadow integrity, duration and outcome gates.",
        ),
        "human_operated_paper": _gate(
            "human_operated_paper",
            receipt_ok and "paper" not in failed_phases,
            detail="Canonical separately reconciled paper-research gates.",
        ),
        "external_human_authorization": _gate(
            "external_human_authorization",
            False,
            detail=(
                "Cannot be granted by software. Independent review and explicit owner approval "
                "remain outside this endpoint."
            ),
        ),
    }
    failed_keys = [str(row.get("key")) for row in failed_rows if row.get("key")]
    missing = [
        "Legacy live/tiny-live promotion is retired; use the canonical reliability audit.",
        *[f"Canonical gate failed: {key}" for key in failed_keys[:8]],
        "Independent human authorization is never inferred by this system.",
    ]
    return {
        "ticker": sym,
        "universe": universe,
        "setup_type": "canonical frozen strategy",
        "status": STATUS_NOT_READY,
        "user_label": "Canonical Research Review — No Live Authority",
        "canonical_reliability_status": canonical_status,
        "canonical_research_evidence_passed": research_passed,
        "legacy_endpoint_retired": True,
        "legacy_statuses_suppressed": [
            STATUS_BACKTEST_REPLAY,
            STATUS_TINY_LIVE,
            STATUS_VALIDATION,
            STATUS_LIVE_READY,
        ],
        "gates": gates,
        "gates_passed_count": int(canonical.get("passed_gate_count") or 0),
        "gates_total": int(canonical.get("total_gate_count") or 0) + 1,
        "all_gates_passed": False,
        "missing_before_live": missing,
        "failed_gate_count": int(canonical.get("failed_gate_count") or 0),
        "canonical_audit": canonical,
        "tiny_live_plan": None,
        "journal_plan": None,
        "journal_state": {},
        "sandbox_warnings": sandbox_warnings(universe, sym),
        "research_only": True,
        "requires_human_approval": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "broker_access": False,
        "order_authority": False,
        "disclaimer": (
            "Canonical research evidence only. This compatibility endpoint cannot "
            "authorize paper, evaluation-account, live, broker, order, or capital activity."
        ),
    }


def run_live_readiness(
    *,
    ticker: Optional[str] = None,
    universe: Optional[str] = None,
    all_universes: bool = False,
    period: str = "6mo",
    safe: bool = True,
) -> Dict[str, Any]:
    if ticker:
        sym = ticker.upper().strip()
        memberships = ticker_universe_membership(sym)
        uni = universe or (memberships[0] if memberships else "active_trading")
        rows = [evaluate_live_readiness(sym, uni, period=period, safe=safe)]
    else:
        pairs = resolve_edge_scan_tickers(universe=universe, all_universes=all_universes)
        rows = [
            evaluate_live_readiness(p["ticker"], p["universe"], period=period, safe=safe)
            for p in pairs
        ]

    status_counts: Dict[str, int] = {}
    for row in rows:
        status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1

    return {
        "title": "Canonical Reliability — Legacy Live-Readiness Route Retired",
        "generated_at": _utc_now(),
        "universe": universe or (ticker or ("all" if all_universes else "active_trading")),
        "period": period,
        "rows": rows,
        "summary": {
            "total": len(rows),
            "live_ready_research_only": 0,
            "tiny_live_test_only": 0,
            "replay_needed": 0,
            "validation_in_progress": 0,
            "not_ready": status_counts.get(STATUS_NOT_READY, 0),
            "canonical_eval_ready_research_evidence": sum(
                row.get("canonical_reliability_status") == "EVAL_READY" for row in rows
            ),
            "evaluation_account_authorized": 0,
            "live_trading_authorized": 0,
        },
        "research_only": True,
        "legacy_endpoint_retired": True,
    }


def format_live_readiness_console(payload: Dict[str, Any]) -> str:
    s = payload.get("summary") or {}
    lines = [
        f"🛡️  {payload.get('title')}",
        (
            f"Canonical EVAL_READY research evidence: "
            f"{s.get('canonical_eval_ready_research_evidence', 0)} · "
            f"No authority: {s.get('not_ready', 0)}"
        ),
        "Legacy live/tiny-live promotion is retired. Research-only; no execution authority.",
        "",
    ]
    for row in payload.get("rows") or []:
        lines.append(
            f"  · {row.get('ticker')} [{row.get('universe')}] "
            f"{row.get('setup_type')} → {row.get('status')} ({row.get('user_label')})"
        )
        lines.append(
            f"      Gates: {row.get('gates_passed_count')}/{row.get('gates_total')} passed"
        )
        canonical = row.get("canonical_audit") or {}
        lines.append(
            f"      Canonical={row.get('canonical_reliability_status')} "
            f"receipt_verified={canonical.get('receipt_verified')} "
            f"failed={canonical.get('failed_gate_count')}"
        )
        for item in row.get("missing_before_live") or []:
            lines.append(f"      ⚠️  Missing: {item}")
        if row.get("sandbox_warnings"):
            lines.append(f"      ⚠️  Sandbox: {' · '.join(row['sandbox_warnings'][:3])}")
    return "\n".join(lines)


def write_live_readiness_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"live_readiness_{ts}.json"
    latest = REPORTS / "live_readiness_latest.json"
    md_path = REPORTS / f"live_readiness_{ts}.md"
    text = json.dumps(payload, indent=2, default=str)
    json_path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        "",
        "*Legacy live/tiny-live promotion is retired. Canonical research evidence only; no execution authority.*",
        "",
        "| Ticker | Universe | Status | Label | Gates | Missing |",
        "|--------|----------|--------|-------|-------|---------|",
    ]
    for row in payload.get("rows") or []:
        md_lines.append(
            f"| {row.get('ticker')} | {row.get('universe')} | {row.get('status')} | "
            f"{row.get('user_label')} | {row.get('gates_passed_count')}/{row.get('gates_total')} | "
            f"{'; '.join(row.get('missing_before_live') or [])} |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def build_live_readiness_ui_payload(*, ticker: Optional[str] = None) -> Dict[str, Any]:
    """Compact cards for /research dashboard."""
    if ticker:
        payload = run_live_readiness(ticker=ticker, safe=True)
        rows = payload.get("rows") or []
    else:
        payload = run_live_readiness(universe="active_trading", safe=True)
        rows = (payload.get("rows") or [])[:12]

    def card(name: str, key: str) -> Dict[str, Any]:
        passed = sum(1 for r in rows if (r.get("gates") or {}).get(key, {}).get("passed"))
        failed = len(rows) - passed
        return {"name": name, "passed": passed, "failed": failed, "total": len(rows)}

    return {
        "generated_at": payload.get("generated_at"),
        "summary": payload.get("summary"),
        "cards": {
            "canonical_receipt": card("Canonical Receipt", "canonical_receipt"),
            "historical_research": card("Historical Research", "historical_research"),
            "prospective_shadow": card("Prospective Shadow", "prospective_shadow"),
            "human_operated_paper": card("Human-Operated Paper", "human_operated_paper"),
            "external_human_authorization": {
                "name": "External Human Authorization",
                "with_outcomes": 0,
                "total": len(rows),
            },
        },
        "rows": [
            {
                "ticker": r.get("ticker"),
                "status": r.get("status"),
                "user_label": r.get("user_label"),
                "gates_passed": r.get("gates_passed_count"),
                "missing": r.get("missing_before_live"),
                "canonical_reliability_status": r.get("canonical_reliability_status"),
                "evaluation_account_authorized": False,
                "live_trading_authorized": False,
            }
            for r in rows
        ],
        "research_only": True,
        "legacy_endpoint_retired": True,
    }


def contains_forbidden_language(text: str) -> List[str]:
    lower = text.lower()
    return [p for p in FORBIDDEN_PHRASES if p in lower]


def validate_research_language(payload: Dict[str, Any]) -> Dict[str, Any]:
    blob = json.dumps(payload, default=str)
    hits = contains_forbidden_language(blob)
    return {"clean": not hits, "forbidden_phrases_found": hits}
