"""SUPERVISOR1 — prioritized action plan (do now / next / later / ignore / blocked)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.supervisor.project_memory import append_decision_log, save_action_queue
from src.supervisor.supervisor_state import build_supervisor_state, load_owner_profile


def build_action_plan(state: Optional[Dict[str, Any]] = None, *, persist: bool = True) -> Dict[str, Any]:
    state = state if state is not None else build_supervisor_state()
    owner = load_owner_profile()
    stabilize = (owner.get("decision_preferences") or {}).get("stabilize_before_expanding", True)

    do_now: List[Dict[str, Any]] = []
    do_next: List[Dict[str, Any]] = []
    later: List[Dict[str, Any]] = []
    ignore: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []

    nxt = state.get("next_recommended_action") or {}
    if nxt.get("command"):
        do_now.append(
            _action(
                action=nxt.get("action", "Next recommended step"),
                command=nxt["command"],
                priority=nxt.get("priority", "high"),
                reason=nxt.get("reason", ""),
                impact="Unblocks daily research workflow",
                risk="low",
            )
        )

    for sym in state.get("stale_data_warnings") or []:
        ticker = sym.split(":")[0].strip()
        do_now.append(
            _action(
                action=f"Refresh stale data for {ticker}",
                command=f"python main.py datafill-run --tickers {ticker} --safe",
                priority="high",
                reason="Stale OHLCV or live price mismatch",
                impact="Accurate risk plans and ranking",
                risk="low",
            )
        )

    if not state.get("chart_watch_available"):
        do_next.append(
            _action(
                action="Run chart watch on core tickers",
                command="python main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe",
                priority="medium",
                reason="Chart watch cache missing",
                impact="Dashboard chart panel populated",
                risk="low",
            )
        )

    do_next.append(
        _action(
            action="Daily supervisor pass",
            command="python main.py supervisor-daily --safe",
            priority="medium",
            reason="Keeps ops visibility without heavy full-cycle",
            impact="Updated supervisor review and queue",
            risk="low",
        )
    )

    if state.get("top5_status", {}).get("qualified_count", 0) == 0:
        do_next.append(
            _action(
                action="Review blockers before changing gates",
                command="python main.py blocker-report --latest",
                priority="medium",
                reason="Top 5 empty — expected under strict gates",
                impact="Clarifies what evidence is missing",
                risk="low",
            )
        )

    later.extend(
        [
            _action(
                action="Advanced chart pattern backtests",
                command="python main.py refresh-pattern-backtests --tickers PLTR AMD",
                priority="low",
                reason="CHART-WATCHER1 MVP done — defer perfection",
                impact="Pattern evidence for Top 5",
                risk="medium",
            ),
            _action(
                action="Anchored VWAP in chart watcher",
                command="# design only — not implemented",
                priority="low",
                reason="Session VWAP sufficient for MVP",
                impact="Richer intraday structure",
                risk="low",
            ),
        ]
    )

    ignore.extend(
        [
            _action(
                action="Broker execution integration",
                command="# blocked by policy",
                priority="ignore",
                reason="Research-only system — permanently out of scope",
                impact="none",
                risk="high",
            ),
            _action(
                action="Auto-implement AI upgrades without approval",
                command="# blocked by supervisor gate",
                priority="ignore",
                reason="Implementation gate requires owner approval",
                impact="none",
                risk="high",
            ),
        ]
    )

    for phase in state.get("blocked_phases") or []:
        blocked.append(
            _action(
                action=f"Phase blocked: {phase}",
                command="# manual approval required",
                priority="blocked",
                reason="Safety / scope boundary",
                impact="none",
                risk="high",
            )
        )

    if stabilize and state.get("system_usable_today"):
        # Demote feature expansion when stable
        for item in list(later):
            if "pattern" in item.get("action", "").lower():
                item["reason"] = (item.get("reason") or "") + " [Stabilize Now mode]"

    plan = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "mode": "Stabilize Now" if stabilize else "Keep Building",
        "do_now": _dedupe(do_now)[:8],
        "do_next": _dedupe(do_next)[:8],
        "later": _dedupe(later)[:10],
        "ignore": ignore[:6],
        "blocked": blocked[:6],
        "research_only": True,
    }

    if persist:
        queue_items = plan["do_now"] + plan["do_next"]
        save_action_queue(queue_items)
        append_decision_log(
            {
                "type": "action_plan",
                "mode": plan["mode"],
                "do_now_count": len(plan["do_now"]),
                "summary": plan["do_now"][0].get("action") if plan["do_now"] else "maintain",
            }
        )
    return plan


def _action(
    *,
    action: str,
    command: str,
    priority: str,
    reason: str,
    impact: str,
    risk: str,
) -> Dict[str, Any]:
    return {
        "action": action,
        "command": command,
        "priority": priority,
        "reason": reason,
        "expected_impact": impact,
        "risk_level": risk,
        "research_only": True,
    }


def _dedupe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out = []
    for it in items:
        key = (it.get("action"), it.get("command"))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def run_supervisor_plan() -> Dict[str, Any]:
    state = build_supervisor_state()
    return build_action_plan(state)


def format_supervisor_plan_console(plan: Dict[str, Any]) -> str:
    lines = ["", f"🗂️  Supervisor Plan — mode: {plan.get('mode')}"]
    for bucket in ("do_now", "do_next", "later", "ignore", "blocked"):
        items = plan.get(bucket) or []
        if not items:
            continue
        lines.append(f"\n{bucket.replace('_', ' ').upper()}:")
        for it in items[:6]:
            lines.append(f"  · [{it.get('priority')}] {it.get('action')}")
            lines.append(f"    $ {it.get('command')}")
    return "\n".join(lines)


def format_supervisor_queue_console(plan: Dict[str, Any]) -> str:
    lines = ["", "📥 Supervisor Action Queue"]
    for it in (plan.get("do_now") or []) + (plan.get("do_next") or []):
        lines.append(
            f"  · [{it.get('priority')}] {it.get('action')} (risk={it.get('risk_level')})\n"
            f"    reason: {it.get('reason')}\n"
            f"    $ {it.get('command')}"
        )
    if len(lines) == 1:
        lines.append("  (empty — run supervisor-plan)")
    return "\n".join(lines)
