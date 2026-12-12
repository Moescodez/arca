"""AUTO-IMPROVE — autonomous data-health and gap-fill loop (research-only)."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from configs.supervisor import REPORTS_DIR, SUPERVISOR_DATA_DIR
from src.research.analyst_inspection import DESK_FIX_COMMANDS, DESK_LABELS, inspect_ticker_desks
from src.research.ticker_data import load_universes_config, resolve_universe_tickers

IMPROVEMENT_CYCLE_PATH = SUPERVISOR_DATA_DIR / "improvement_cycle_latest.json"
STOP_FLAG_NAME = ".stop_auto_improve"

FORBIDDEN_PHRASES = (
    "buy now",
    "sell now",
    "must enter",
    "guaranteed",
    "place order",
    "execute trade",
    "auto-trading",
    "broker execution",
)

# price/OHLCV → technicals → patterns → risk plan → backtest → fundamentals → news
ACTION_PRIORITY: Tuple[str, ...] = (
    "ohlcv",
    "technicals",
    "patterns",
    "risk_plan",
    "backtest",
    "fundamentals",
    "news",
)

DESK_TO_GAP = {
    "technicals": "technicals",
    "patterns": "patterns",
    "risk_plan": "risk_plan",
    "backtest": "backtest",
    "fundamentals": "fundamentals",
    "news": "news",
}

CANNOT_AUTO_FIX = [
    "Missing API keys (NEWS_API_KEY, FINNHUB_API_KEY) — add to .env",
    "Quartr manual notes — optional human research input",
    "Evidence gate blocks — not overridden by auto-improve",
    "Broker/trade execution — permanently blocked",
    "LLM thesis polish — off by default; rules-only gap fill",
    "Insufficient historical sample for backtest — may remain INSUFFICIENT until more data",
]

logger = logging.getLogger("auto_improver")

_OHLCV_OK_STATUSES = frozenset({"DATA_OK", "ok"})


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _stop_flag_path() -> Path:
    return _repo_root() / STOP_FLAG_NAME


def _automation_log_path() -> Path:
    return _repo_root() / "logs" / "auto_improve.log"


def _setup_logger() -> None:
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return
    log_path = _automation_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    fh = logging.FileHandler(log_path)
    fh.setFormatter(formatter)
    logger.addHandler(fh)
    ch = logging.StreamHandler()
    ch.setFormatter(formatter)
    logger.addHandler(ch)


def _load_batching_config() -> Dict[str, Any]:
    cfg = load_universes_config()
    return cfg.get("batching") or {}


def load_improvement_cycle_cached() -> Dict[str, Any]:
    """Read last cycle artifact — no live scans."""
    if not IMPROVEMENT_CYCLE_PATH.exists():
        return {}
    try:
        return json.loads(IMPROVEMENT_CYCLE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_cycle_tickers(
    universe: str = "custom_watchlist",
    tickers: Optional[List[str]] = None,
    limit: Optional[int] = None,
    safe: bool = True,
) -> List[str]:
    if tickers:
        out = [str(t).upper().strip() for t in tickers if t and str(t).strip()]
    else:
        out = resolve_universe_tickers(universe)

    batching = _load_batching_config()
    max_safe = int(batching.get("max_tickers_per_safe_scan") or 25)
    cap = limit if limit is not None else max_safe
    if safe:
        cap = min(cap, max_safe)
    return out[:cap]


def _chart_ohlcv_status(sym: str) -> Tuple[Optional[str], int]:
    """Return (status, bars) for the persisted 1D chart artifact."""
    try:
        from src.research.chart_cache import load_chart_artifact

        art = load_chart_artifact(sym, "1D")
        if not art:
            return None, 0
        from src.supervisor.evidence_freshness import daily_chart_freshness

        if daily_chart_freshness(art) == "stale":
            return "STALE_DATA", int(art.get("bars") or 0)
        return str(art.get("status") or ""), int(art.get("bars") or 0)
    except Exception:
        return None, 0


def detect_ohlcv_gap(sym: str, record: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    """Detect OHLCV gaps from persisted chart artifacts first, then live diagnosis."""
    sym = sym.upper().strip()
    chart_status, bars = _chart_ohlcv_status(sym)
    if chart_status in _OHLCV_OK_STATUSES and bars > 0:
        return False, "ok"
    if chart_status == "missing" or (chart_status is None and bars == 0):
        pass  # fall through to other checks
    elif chart_status and chart_status not in _OHLCV_OK_STATUSES:
        return True, f"ohlcv_1d_{chart_status.lower()}"

    if record:
        ds = str(record.get("data_status") or "")
        if ds in ("BAD_DATA", "STALE", "MISSING_DATA"):
            return True, f"data_status_{ds}"

    try:
        from src.research.diagnose_price_data import diagnose_ticker_price_data

        diag = diagnose_ticker_price_data(sym)
        if diag.get("data_status") == "BAD_DATA":
            return True, "price_BAD_DATA"
        if diag.get("cache_stale"):
            return True, "price_cache_stale"
    except Exception:
        pass

    if not record:
        return True, "no_board_record"

    return False, "ok"


def _load_record_for_gap_scan(sym: str) -> Optional[Dict[str, Any]]:
    """Load an enriched board record after resyncing artifact-only overlays."""
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.research.board_sync import _load_board_export_record, resync_board_overlay
    from src.research.build_risk_plans import merge_risk_plan_into_record

    sym = sym.upper().strip()
    export = _load_board_export_record(sym)
    if export:
        rec: Dict[str, Any] = dict(export)
    else:
        rec = resync_board_overlay(sym, save=True)
        if not rec.get("source_paths"):
            return None

    enriched = enrich_records_if_needed([rec])[0]
    merged = merge_risk_plan_into_record(enriched)
    if merged.get("data_status") == "MISSING_DATA":
        return None
    return merged


def detect_gaps_for_ticker(sym: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from src.app.ticker_terminal import load_ticker_record

    sym = sym.upper().strip()
    if record is None:
        record = load_ticker_record(sym)

    gaps: List[Dict[str, Any]] = []

    has_ohlcv, ohlcv_reason = detect_ohlcv_gap(sym, record)
    if has_ohlcv:
        gaps.append(
            {
                "gap": "ohlcv",
                "label": "Price / OHLCV",
                "status": "missing",
                "reason": ohlcv_reason,
                "command": f"python main.py refresh-prices --tickers {sym} --safe",
            }
        )

    if record:
        inspection = inspect_ticker_desks(record)
        for desk in inspection.get("desks") or []:
            key = desk.get("key")
            status = desk.get("status")
            if key in ("technicals", "patterns", "risk_plan", "news"):
                from src.research.ticker_data import load_artifact
                from src.supervisor.evidence_freshness import artifact_age_status

                artifact = load_artifact(sym, f"{key}.json") or {}
                freshness, _ = artifact_age_status(artifact, 72 if key == "news" else 96)
                if freshness == "stale":
                    status = "stale"
            if status == "present":
                continue
            gap_key = DESK_TO_GAP.get(key)
            if not gap_key:
                continue
            fundamentals_ready = False
            if gap_key == "fundamentals":
                from src.data.datafill.refresh_fundamentals import load_fundamentals_cache
                cached = load_fundamentals_cache(sym) or {}
                fundamentals_ready = bool(cached.get("fields_total")) and cached.get("fields_present", 0) >= cached["fields_total"]
            gaps.append(
                {
                    "gap": gap_key,
                    "label": desk.get("label") or DESK_LABELS.get(key, key),
                    "status": status,
                    "reason": "Financial fields available; fundamental analysis still needs synthesis" if fundamentals_ready else "Saved evidence is stale" if status == "stale" else desk.get("note") or status,
                    "auto_repair": _backtest_refresh_needed(sym) if gap_key == "backtest" else True,
                    "command": DESK_FIX_COMMANDS.get(key, "").format(ticker=sym),
                }
            )

    priority_index = {g: i for i, g in enumerate(ACTION_PRIORITY)}
    gaps.sort(key=lambda g: priority_index.get(g.get("gap"), 99))

    return {
        "ticker": sym,
        "gaps": gaps,
        "gap_count": len(gaps),
        "has_record": record is not None,
    }


def _execute_ohlcv(sym: str, safe: bool) -> Dict[str, Any]:
    steps: List[str] = []
    try:
        from src.data.datafill.refresh_prices import refresh_prices

        refresh_prices([sym], safe=safe)
        steps.append("refresh_prices")
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200], "steps": steps}

    try:
        from src.research.chart_timeframe_loader import load_chart_timeframe

        _, meta = load_chart_timeframe(sym, "1D", safe=safe, refresh=True, persist=True)
        steps.append("chart_refresh_1d")
        chart_status = str(meta.get("status") or "")
        if chart_status not in _OHLCV_OK_STATUSES:
            return {
                "status": "partial",
                "steps": steps,
                "chart_status": chart_status,
                "warnings": meta.get("warnings") or [],
            }
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200], "steps": steps}

    try:
        from src.research.board_sync import resync_board_overlay

        resync_board_overlay(sym, save=True)
        steps.append("board_resync")
    except Exception:
        pass

    return {"status": "ok", "steps": steps}


def _execute_technicals(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.research.technicals_by_timeframe import refresh_technicals

        payload = refresh_technicals(sym, timeframe="1D", safe=safe)
        block = (payload.get("timeframes") or {}).get("1D") or {}
        if block.get("status") != "ok" or block.get("chart_status") not in _OHLCV_OK_STATUSES:
            return {"status": "partial", "steps": ["technicals_1d"], "result": block.get("chart_status")}
        from src.research.ticker_data import save_artifact

        trend = block.get("trend") or {}
        summary = block.get("structure_label") or (trend.get("label") if isinstance(trend, dict) else str(trend))
        save_artifact(sym, "technicals.json", {**payload, "source_status": "verified",
                      "technical_summary": summary, "technical_bias": summary,
                      "evidence_as_of": _daily_evidence_timestamp(sym)})
        return {"status": "ok", "result": payload.get("status"), "steps": ["technicals_1d"]}
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


def _execute_patterns(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.research.pattern_engine import scan_patterns

        payload = scan_patterns(sym, timeframe="1D", safe=safe)
        block = (payload.get("timeframes") or {}).get("1D") or {}
        if block.get("chart_status") not in _OHLCV_OK_STATUSES:
            return {"status": "partial", "steps": ["pattern_scan_1d"], "result": block.get("chart_status")}
        from src.research.ticker_data import save_artifact

        save_artifact(sym, "patterns.json", {**payload, "source_status": "verified", "scan_completed": True,
                      "chart_status": block.get("chart_status"), "evidence_as_of": _daily_evidence_timestamp(sym)})
        return {
            "status": "ok",
            "steps": ["pattern_scan_1d"],
            "patterns": len(payload.get("patterns") or []),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


def _daily_evidence_timestamp(sym: str) -> Optional[str]:
    from src.research.chart_cache import load_chart_artifact
    from zoneinfo import ZoneInfo

    chart = load_chart_artifact(sym, "1D") or {}
    try:
        stamp = datetime.fromisoformat(str(chart.get("end_timestamp")).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=ZoneInfo("America/New_York"))
        return stamp.isoformat()
    except (TypeError, ValueError):
        return None


def _execute_risk_plan(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.research.build_risk_plans import recompute_risk_plan_from_record, save_risk_plan_file

        # Watchlist members may not exist in the latest global scan export.
        record = _load_record_for_gap_scan(sym)
        if not record:
            return {"status": "partial", "detail": "No ticker record; prior risk evidence preserved"}
        refreshed = recompute_risk_plan_from_record(record)
        plan = refreshed.get("risk_plan") or {}
        save_risk_plan_file(sym, plan)
        complete = bool(plan.get("target_price") and (plan.get("invalidation_price") or plan.get("invalidation_level")))
        return {"status": "ok" if complete else "partial", "steps": ["build_ticker_risk_plan"],
                "risk_status": plan.get("risk_label"), "detail": plan.get("unavailable_reason")}
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


def _execute_backtest(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests

        payload = refresh_pattern_backtests([sym], safe=safe)
        row = next((r for r in payload.get("tickers") or [] if r.get("ticker") == sym), {})
        return {
            "status": "error" if row.get("status") == "ERROR" else "partial" if row.get("insufficient_sample_warning", True) or row.get("status") == "UNAVAILABLE" else "ok",
            "missing_data": row.get("missing_data") or [],
            "steps": ["refresh_pattern_backtests"],
            "detail": row.get("dependability_label"),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


def _execute_fundamentals(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.data.datafill.refresh_fundamentals import load_fundamentals_cache, refresh_fundamentals
        from src.supervisor.evidence_freshness import artifact_age_status
        from src.research.fundamentals_synthesis import synthesize_cached_fundamentals

        cached = load_fundamentals_cache(sym) or {}
        if cached.get("fields_present") and artifact_age_status(cached, 2160)[0] == "current":
            return synthesize_cached_fundamentals(sym)

        payload = refresh_fundamentals([sym], safe=safe)
        row = next((r for r in payload.get("tickers") or [] if r.get("ticker") == sym), {})
        if row.get("fields_present", 0):
            return synthesize_cached_fundamentals(sym)
        return {
            "status": "ok" if row.get("fields_present", 0) else "partial",
            "fields_present": row.get("fields_present", 0),
            "failed_sources": row.get("failed_sources") or [],
            "steps": ["refresh_fundamentals"],
            "detail": row.get("status"),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


def _backtest_refresh_needed(sym: str) -> bool:
    from src.backtest.execution import METHOD_VERSION
    from src.research.ticker_data import load_artifact
    from src.supervisor.evidence_freshness import artifact_age_status

    artifact = load_artifact(sym, "strategy_backtests.json") or {}
    return artifact.get("methodology_version") != METHOD_VERSION or artifact_age_status(artifact, 168)[0] != "current"


def _execute_news(sym: str, safe: bool) -> Dict[str, Any]:
    steps: List[str] = []
    try:
        from src.data.datafill.refresh_catalysts import refresh_catalysts

        payload = refresh_catalysts([sym], safe=safe)
        steps.append("refresh_catalysts")
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200], "steps": steps}

    try:
        from src.research.ticker_data import save_artifact

        row = next((r for r in payload.get("tickers") or [] if r.get("ticker") == sym), {})
        items = row.get("major_news") or []
        if not items:
            return {"status": "partial", "steps": steps, "detail": "No observed headlines; prior evidence preserved"}
        save_artifact(sym, "news.json", {"ticker": sym, "items": items,
                      "source_status": "verified" if len(items) >= 3 else "partial",
                      "fetched_at": row.get("fetched_at"), "failed_sources": row.get("failed_sources") or [],
                      "single_source_warning": row.get("single_source_warning", True)})
        steps.append("persist_news_evidence")
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200], "steps": steps}

    return {"status": "ok", "steps": steps}


def _execute_board_record(sym: str, safe: bool) -> Dict[str, Any]:
    try:
        from src.app.ticker_terminal import refresh_ticker_safe

        payload = refresh_ticker_safe(sym)
        return {"status": "ok", "steps": payload.get("steps_completed") or ["ticker_refresh"]}
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}


GAP_EXECUTORS: Dict[str, Callable[[str, bool], Dict[str, Any]]] = {
    "ohlcv": _execute_ohlcv,
    "technicals": _execute_technicals,
    "patterns": _execute_patterns,
    "risk_plan": _execute_risk_plan,
    "backtest": _execute_backtest,
    "fundamentals": _execute_fundamentals,
    "news": _execute_news,
    "board_record": _execute_board_record,
}


def execute_gap_action(
    sym: str,
    gap: str,
    *,
    safe: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    sym = sym.upper().strip()
    if dry_run:
        return {
            "ticker": sym,
            "gap": gap,
            "status": "planned",
            "dry_run": True,
        }

    executor = GAP_EXECUTORS.get(gap)
    if not executor:
        return {"ticker": sym, "gap": gap, "status": "skipped", "error": "no_executor"}

    result = executor(sym, safe)
    action_status = result.get("status", "ok")
    if action_status == "ok" and gap != "ohlcv":
        try:
            from src.research.board_sync import resync_board_overlay

            resync_board_overlay(sym, save=True)
        except Exception:
            pass
    verification = "unverified"
    try:
        remaining = detect_gaps_for_ticker(sym, _load_record_for_gap_scan(sym))
        verification = "unresolved" if any(g.get("gap") == gap for g in remaining["gaps"]) else "resolved"
        if verification == "unresolved" and action_status == "ok":
            action_status = "partial"
    except Exception:
        if action_status == "ok":
            action_status = "partial"
    return {
        "ticker": sym,
        "gap": gap,
        "status": action_status,
        "verification": verification,
        "dry_run": False,
        **{k: v for k, v in result.items() if k != "status"},
    }


def build_action_queue(tickers: List[str]) -> List[Dict[str, Any]]:
    from src.app.ticker_terminal import load_ticker_record

    actions: List[Dict[str, Any]] = []
    priority_index = {g: i for i, g in enumerate(ACTION_PRIORITY)}

    for sym in tickers:
        record = load_ticker_record(sym)
        gap_payload = detect_gaps_for_ticker(sym, record)
        for gap in gap_payload.get("gaps") or []:
            if gap.get("auto_repair") is False:
                continue
            gap_key = gap.get("gap")
            actions.append(
                {
                    "ticker": sym,
                    "gap": gap_key,
                    "label": gap.get("label"),
                    "status": gap.get("status"),
                    "command": gap.get("command"),
                    "priority": priority_index.get(gap_key, 99),
                }
            )

    actions.sort(key=lambda a: (a.get("priority", 99), a.get("ticker", "")))
    return actions


def write_improvement_cycle(payload: Dict[str, Any]) -> Dict[str, str]:
    SUPERVISOR_DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    from src.supervisor.improvement_store import write_state

    write_state(IMPROVEMENT_CYCLE_PATH, payload)

    ts = datetime.now().strftime("%Y%m%d")
    md_path = REPORTS_DIR / f"auto_improvement_{ts}.md"

    lines = [
        f"# Auto-Improvement Report — {payload.get('generated_at')}",
        "",
        f"Tickers: {payload.get('ticker_count')} | Safe: {payload.get('safe_mode')} | Dry-run: {payload.get('dry_run')}",
        f"Gaps before: {payload.get('pre_scan_gap_total')} → after: {payload.get('post_scan_gap_total')}",
        "",
        "## Improved",
    ]
    for row in payload.get("improved") or []:
        lines.append(f"- {row.get('ticker')}: {row.get('gaps_before')} → {row.get('gaps_after')} gaps")
    lines.extend(["", "## Still missing"])
    for item in (payload.get("still_missing") or [])[:15]:
        gap_names = ", ".join(g.get("gap") for g in item.get("gaps") or [])
        lines.append(f"- {item.get('ticker')}: {gap_names}")
    lines.extend(["", "## Next manual steps"])
    for step in payload.get("next_manual_steps") or []:
        lines.append(f"- {step}")
    lines.extend(["", "## Cannot auto-fix"])
    for note in payload.get("cannot_auto_fix") or []:
        lines.append(f"- {note}")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(IMPROVEMENT_CYCLE_PATH), "markdown": str(md_path)}


def _run_improvement_cycle(
    tickers: List[str],
    *,
    safe: bool = True,
    max_actions: int = 20,
    dry_run: bool = False,
    universe: str = "custom_watchlist",
) -> Dict[str, Any]:
    from src.app.ticker_terminal import load_ticker_record
    from src.supervisor.project_memory import append_decision_log

    started = _now()
    actions_taken: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    pre_scan: List[Dict[str, Any]] = []
    for sym in tickers:
        record = load_ticker_record(sym)
        pre_scan.append(detect_gaps_for_ticker(sym, record))

    queue = build_action_queue(tickers)
    from src.supervisor.repair_history import eligible_actions, record_repair

    if dry_run:
        deferred = []
    else:
        queue, deferred = eligible_actions(queue)
    to_run = queue[:max_actions]

    batching = _load_batching_config()
    delay = float(batching.get("delay_seconds_between_batches") or 1.5)
    batch_size = int(batching.get("default_batch_size") or 5)

    action_count = 0
    for action in to_run:
        sym = action["ticker"]
        gap = action["gap"]

        if action_count > 0 and action_count % batch_size == 0 and safe and not dry_run:
            time.sleep(delay)

        result = execute_gap_action(sym, gap, safe=safe, dry_run=dry_run)
        actions_taken.append({**action, **result})
        record_repair(result)

        if result.get("status") == "error":
            errors.append(result)

        action_count += 1

    post_scan: List[Dict[str, Any]] = []
    improved: List[Dict[str, Any]] = []
    still_missing: List[Dict[str, Any]] = []

    for sym in tickers:
        if dry_run:
            record = load_ticker_record(sym)
        else:
            record = _load_record_for_gap_scan(sym)
        after = detect_gaps_for_ticker(sym, record)
        post_scan.append(after)

        before = next((p for p in pre_scan if p["ticker"] == sym), {})
        before_count = before.get("gap_count", 0)
        after_count = after.get("gap_count", 0)

        if after_count < before_count:
            improved.append(
                {
                    "ticker": sym,
                    "gaps_before": before_count,
                    "gaps_after": after_count,
                    "resolved": before_count - after_count,
                }
            )
        if after_count > 0:
            still_missing.append(after)

    next_manual: List[str] = []
    for item in still_missing[:10]:
        top_gaps = item.get("gaps") or []
        if top_gaps:
            g = top_gaps[0]
            item_sym = item.get("ticker") or ""
            next_manual.append(f"{item_sym}: {g.get('label')} — {g.get('command')}")

    payload = {
        "title": "ThesisIQ Auto-Improve Cycle",
        "generated_at": _now(),
        "started_at": started,
        "universe": universe,
        "tickers_scanned": tickers,
        "ticker_count": len(tickers),
        "safe_mode": safe,
        "dry_run": dry_run,
        "max_actions": max_actions,
        "actions_planned": len(to_run),
        "actions_taken": actions_taken,
        "actions_deferred": deferred,
        "improved": improved,
        "still_missing": still_missing,
        "still_missing_count": len(still_missing),
        "errors": errors,
        "next_manual_steps": next_manual,
        "cannot_auto_fix": list(CANNOT_AUTO_FIX),
        "pre_scan_gap_total": sum(p.get("gap_count", 0) for p in pre_scan),
        "post_scan_gap_total": sum(p.get("gap_count", 0) for p in post_scan),
        "mode": "rules_only",
        "research_only": True,
        "llm_enabled": False,
    }

    paths = write_improvement_cycle(payload)
    payload["report_paths"] = paths

    if not dry_run:
        append_decision_log(
            {
                "type": "auto_improve_cycle",
                "summary": (
                    f"{len(improved)} tickers improved, "
                    f"{payload['still_missing_count']} still gapped, {len(errors)} errors"
                ),
                "actions": len(actions_taken),
            }
        )

    return payload


def run_improvement_cycle(tickers: List[str], *, safe: bool = True, max_actions: int = 20,
                          dry_run: bool = False, universe: str = "custom_watchlist") -> Dict[str, Any]:
    """Serialize manual, launchd and daemon repairs; never overlap cycles."""
    from src.supervisor.improvement_store import maintenance_lease

    if max_actions < 0:
        raise ValueError("max_actions must be nonnegative")
    with maintenance_lease(SUPERVISOR_DATA_DIR / "repair_cycle.lock") as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "repair_cycle_already_running",
                    "generated_at": _now(), "actions_taken": [], "research_only": True}
        return _run_improvement_cycle(tickers, safe=safe, max_actions=max_actions,
                                      dry_run=dry_run, universe=universe)


def format_improvement_cycle_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        f"🔧 Auto-Improve Cycle — {payload.get('generated_at')}",
        f"   Tickers: {payload.get('ticker_count')} | Safe: {payload.get('safe_mode')} | Dry-run: {payload.get('dry_run')}",
        f"   Gaps: {payload.get('pre_scan_gap_total')} → {payload.get('post_scan_gap_total')}",
    ]

    if payload.get("dry_run"):
        lines.append(f"   📋 Planned actions: {payload.get('actions_planned')}")
        for act in (payload.get("actions_taken") or [])[:10]:
            lines.append(f"      · {act.get('ticker')} {act.get('gap')} ({act.get('label')})")
        extra = len(payload.get("actions_taken") or []) - 10
        if extra > 0:
            lines.append(f"      … and {extra} more")
    else:
        lines.append(f"   ✅ Actions run: {len(payload.get('actions_taken') or [])}")
        for row in (payload.get("improved") or [])[:8]:
            lines.append(f"      ↑ {row.get('ticker')}: {row.get('gaps_before')} → {row.get('gaps_after')} gaps")

    if payload.get("errors"):
        lines.append(f"   ❌ Errors: {len(payload['errors'])}")
        for err in payload["errors"][:3]:
            lines.append(f"      · {err.get('ticker')} {err.get('gap')}: {str(err.get('error', ''))[:60]}")

    if payload.get("still_missing_count"):
        lines.append(f"   ⚠️  Still gapped: {payload.get('still_missing_count')} tickers")
        for step in (payload.get("next_manual_steps") or [])[:5]:
            lines.append(f"      → {step}")

    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 Report: {paths['markdown']}")

    return "\n".join(lines)


def run_improvement_once(
    universe: str = "custom_watchlist",
    tickers: Optional[List[str]] = None,
    limit: Optional[int] = None,
    safe: bool = True,
    max_actions: int = 20,
    dry_run: bool = False,
) -> Dict[str, Any]:
    resolved = resolve_cycle_tickers(universe, tickers, limit, safe)
    return run_improvement_cycle(
        resolved,
        safe=safe,
        max_actions=max_actions,
        dry_run=dry_run,
        universe=universe,
    )


def create_stop_flag() -> None:
    _setup_logger()
    _stop_flag_path().write_text(_now(), encoding="utf-8")
    logger.info("🛑 Stop flag created for auto-improve daemon")


def clear_stop_flag() -> None:
    path = _stop_flag_path()
    if path.exists():
        path.unlink()


def run_daemon(
    *,
    universe: str = "custom_watchlist",
    safe: bool = True,
    max_actions: int = 20,
    limit: Optional[int] = None,
) -> None:
    import schedule

    _setup_logger()
    clear_stop_flag()
    logger.info("🚀 Auto-improve daemon started")
    logger.info("   Schedule: every 4 hours + daily @ 07:00 local")

    def _scheduled_cycle() -> None:
        if _stop_flag_path().exists():
            return
        logger.info("🔧 Starting scheduled improvement cycle")
        try:
            payload = run_improvement_once(
                universe=universe,
                limit=limit,
                safe=safe,
                max_actions=max_actions,
                dry_run=False,
            )
            logger.info(format_improvement_cycle_console(payload))
        except Exception as exc:
            logger.error(f"Cycle failed: {exc}")

    schedule.every(4).hours.do(_scheduled_cycle)
    schedule.every().day.at("07:00").do(_scheduled_cycle)

    while True:
        if _stop_flag_path().exists():
            logger.info("🛑 Stop flag detected. Shutting down auto-improve daemon.")
            clear_stop_flag()
            break
        schedule.run_pending()
        time.sleep(60)
