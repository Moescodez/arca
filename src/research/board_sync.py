"""Phase 9 — board record repair and artifact-to-board synthesis."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.utils.atomic_json import atomic_write_json
from src.research.ticker_data import (
    ARTIFACT_FILES,
    artifact_path,
    company_dir,
    list_artifacts,
    load_artifact,
    source_status_for_artifact,
)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
BOARD_OVERLAY_NAME = "board_record.json"

CRITICAL_ARTIFACTS = ("profile.json", "technicals.json", "risk_plan.json")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _board_overlay_path(ticker: str) -> Path:
    return company_dir(ticker) / BOARD_OVERLAY_NAME


def _load_board_export_record(ticker: str) -> Optional[Dict[str, Any]]:
    from src.app.research_dashboard import load_latest_research_records

    sym = ticker.upper().strip()
    records, source, generated_at = load_latest_research_records()
    for rec in records:
        if str(rec.get("ticker", "")).upper() == sym:
            out = dict(rec)
            out["board_record_exists"] = True
            out["synthesized_from_artifacts"] = False
            out["board_source"] = source or "research_board_export"
            out["board_generated_at"] = generated_at or ""
            return out
    return None


def _load_overlay_record(ticker: str) -> Optional[Dict[str, Any]]:
    path = _board_overlay_path(ticker)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("ticker"):
            data.setdefault("board_record_exists", True)
            data.setdefault("synthesized_from_artifacts", data.get("synthesized_from_artifacts", True))
            data["board_source"] = str(data.get("board_source") or str(path))
            return data
    except Exception:
        pass
    return None


def _missing_sections(artifacts: Dict[str, str]) -> List[str]:
    missing = [name.replace(".json", "") for name, st in artifacts.items() if st == "missing"]
    return missing


def _present_artifact_paths(ticker: str, artifacts: Dict[str, str]) -> Dict[str, str]:
    sym = ticker.upper()
    paths: Dict[str, str] = {}
    for name, status in artifacts.items():
        if status == "present":
            paths[name] = str(artifact_path(sym, name))
    return paths


def build_ticker_record_from_artifacts(ticker: str) -> Dict[str, Any]:
    """Synthesize a board-compatible record from local artifacts only — no fabricated scores."""
    sym = ticker.upper().strip()
    artifacts = list_artifacts(sym)
    present_paths = _present_artifact_paths(sym, artifacts)
    missing = _missing_sections(artifacts)

    if not present_paths:
        return _missing_data_record(sym, missing, present_paths)

    profile = load_artifact(sym, "profile.json") or {}
    technicals = load_artifact(sym, "technicals.json") or {}
    tech_mtf = load_artifact(sym, "technicals_by_timeframe.json") or {}
    patterns_mtf = load_artifact(sym, "patterns_by_timeframe.json") or {}
    risk = load_artifact(sym, "risk_plan.json") or {}
    ai = load_artifact(sym, "ai_thesis.json") or load_artifact(sym, "ai_research_brief.json") or {}
    confluence = load_artifact(sym, "confluence.json") or {}
    options = load_artifact(sym, "options_research.json") or {}
    news = load_artifact(sym, "news.json") or {}
    earnings = load_artifact(sym, "earnings_intel.json") or {}
    workspace = load_artifact(sym, "workspace.json") or {}

    tech_grade = None
    if technicals.get("source_status") not in (None, "missing"):
        ts = technicals.get("trend_summary") or technicals.get("structure_explanation")
        if ts:
            tech_grade = "unknown"

    data_status = "OK"
    if any(artifacts.get(a) == "missing" for a in CRITICAL_ARTIFACTS):
        data_status = "WARNING"
    if len(present_paths) <= 1:
        data_status = "MISSING_DATA"

    blockers: List[str] = []
    for src in (risk, confluence, ai):
        for b in src.get("blockers") or src.get("block_reasons") or []:
            if b and b not in blockers:
                blockers.append(str(b))

    record: Dict[str, Any] = {
        "ticker": sym,
        "company_name": profile.get("company_name") or profile.get("name") or "unknown",
        "sector": profile.get("sector") or workspace.get("sector") or "unknown",
        "data_status": data_status,
        "board_record_exists": False,
        "synthesized_from_artifacts": True,
        "source_paths": present_paths,
        "missing_sections": missing,
        "research_only": True,
        "synthesized_at": _now_iso(),
        "setup_label": tech_grade,
        "research_classification": confluence.get("confluence_label") or "Manual Review Required",
        "watch_reason": blockers[0] if blockers else None,
        "risk_status": risk.get("risk_label") or ("unknown" if risk else "missing"),
        "trade_allowed": False,
        "analyst_reports": {
            "research_board": {
                "final_research_summary": ai.get("ai_research_brief")
                or ai.get("summary")
                or profile.get("summary")
                or "unknown",
                "research_classification": confluence.get("confluence_label") or "unknown",
                "key_risks": ", ".join(blockers[:5]) if blockers else "unknown",
            },
            "technical": {
                "technical_summary": technicals.get("structure_explanation") or "unknown",
                "source_status": source_status_for_artifact(technicals),
                "strongest_timeframe": tech_mtf.get("strongest_timeframe"),
                "default_timeframe": "1D",
                "chart_status": (tech_mtf.get("timeframes") or {}).get("1D", {}).get("chart_status"),
                "pattern_status": "loaded" if patterns_mtf.get("pattern_count") else "missing",
                "pattern_qa_status": None,
                "latest_pattern_candidate": (
                    (patterns_mtf.get("patterns") or [{}])[0].get("pattern_name")
                    if patterns_mtf.get("patterns")
                    else None
                ),
                "missing_timeframe_warnings": [
                    tf
                    for tf, block in (tech_mtf.get("timeframes") or {}).items()
                    if block.get("chart_status") not in ("DATA_OK", "ok")
                ][:5],
            },
            "risk": {
                "risk_label": risk.get("risk_label") or "unknown",
                "invalidation": risk.get("invalidation"),
                "target": risk.get("target"),
                "estimated_rr": risk.get("estimated_rr"),
            },
            "options": {
                "options_label": options.get("strategy_label") or options.get("provider_status") or "unknown",
            },
        },
        "research_board_summary": {
            "final_research_summary": ai.get("ai_research_brief") or ai.get("summary") or "unknown",
            "research_classification": confluence.get("confluence_label") or "unknown",
        },
        "confluence_score": confluence.get("confluence_score"),
        "next_earnings_date": earnings.get("earnings_date"),
        "news_item_count": len(news.get("items") or []),
    }
    return record


def _missing_data_record(
    sym: str,
    missing: List[str],
    paths: Dict[str, str],
) -> Dict[str, Any]:
    return {
        "ticker": sym,
        "data_status": "MISSING_DATA",
        "board_record_exists": False,
        "synthesized_from_artifacts": False,
        "source_paths": paths,
        "missing_sections": missing or ["all"],
        "research_only": True,
        "research_classification": "Manual Review Required",
        "company_name": "unknown",
        "sector": "unknown",
        "analyst_reports": {},
        "research_board_summary": {
            "final_research_summary": "No local artifacts found for this ticker.",
        },
    }


def resync_board_overlay(ticker: str, *, save: bool = True) -> Dict[str, Any]:
    """Rebuild board overlay from current on-disk artifacts (ignores stale overlay)."""
    sym = ticker.upper().strip()
    synthesized = build_ticker_record_from_artifacts(sym)
    if save and synthesized.get("source_paths"):
        synthesized["board_record_exists"] = True
        synthesized["synthesized_from_artifacts"] = True
        _save_overlay(sym, synthesized)
        synthesized["board_file_updated"] = str(_board_overlay_path(sym))
    return synthesized


def ensure_ticker_board_record(ticker: str, *, refresh_if_missing: bool = False) -> Dict[str, Any]:
    """Return board record from export, overlay, synthesis, or clean missing-data object."""
    sym = ticker.upper().strip()
    export_rec = _load_board_export_record(sym)
    if export_rec:
        return export_rec

    overlay = _load_overlay_record(sym)
    if overlay and not refresh_if_missing:
        return overlay

    synthesized = resync_board_overlay(sym, save=bool(refresh_if_missing))
    return synthesized


def _save_overlay(ticker: str, record: Dict[str, Any]) -> Path:
    path = _board_overlay_path(ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(record)
    payload["updated_at"] = _now_iso()
    atomic_write_json(path, payload, indent=2, default=str)
    return path


def board_health() -> Dict[str, Any]:
    """Summarize board export vs artifact coverage."""
    from src.research.ticker_data import resolve_universe_tickers

    export_tickers: List[str] = []
    try:
        from src.app.research_dashboard import load_latest_research_records

        records, source, _ = load_latest_research_records()
        export_tickers = [str(r.get("ticker", "")).upper() for r in records if r.get("ticker")]
    except Exception:
        source = None

    watchlist = resolve_universe_tickers("core_watchlist") + resolve_universe_tickers("custom_watchlist")
    candidates = sorted(set(export_tickers + watchlist))
    rows = []
    synthesized_count = 0
    missing_count = 0
    for sym in candidates:
        if sym in export_tickers:
            status = "export"
        else:
            arts = list_artifacts(sym)
            present = sum(1 for v in arts.values() if v == "present")
            if present:
                status = "artifacts_only"
                synthesized_count += 1
            else:
                status = "missing"
                missing_count += 1
        rows.append({"ticker": sym, "status": status, "artifact_count": sum(1 for v in list_artifacts(sym).values() if v == "present")})

    return {
        "generated_at": _now_iso(),
        "board_source": source,
        "export_ticker_count": len(export_tickers),
        "synthesized_candidates": synthesized_count,
        "missing_candidates": missing_count,
        "tickers": rows,
        "research_only": True,
    }


def board_sync(tickers: List[str], *, repair: bool = True) -> Dict[str, Any]:
    """Repair board overlays for tickers with artifacts but no export record."""
    results = []
    updated = 0
    for raw in tickers:
        sym = raw.upper().strip()
        before_export = _load_board_export_record(sym) is not None
        rec = ensure_ticker_board_record(sym, refresh_if_missing=repair)
        results.append(
            {
                "ticker": sym,
                "board_record_exists": bool(rec.get("board_record_exists") or before_export),
                "synthesized": bool(rec.get("synthesized_from_artifacts")),
                "artifacts_found": len(rec.get("source_paths") or {}),
                "missing_sections": rec.get("missing_sections") or [],
                "board_file_updated": rec.get("board_file_updated") or (str(_board_overlay_path(sym)) if repair and rec.get("synthesized_from_artifacts") else None),
                "source_paths": rec.get("source_paths") or {},
            }
        )
        if repair and rec.get("synthesized_from_artifacts"):
            updated += 1

    return {
        "generated_at": _now_iso(),
        "repair": repair,
        "updated_count": updated,
        "results": results,
        "research_only": True,
    }


def _pipeline_thesis_grade(tracking_score: float) -> str:
    if tracking_score >= 7.0:
        return "High Conviction"
    if tracking_score >= 4.0:
        return "Mixed / Research"
    return "Weak / Pass"


def _pipeline_research_classification(tracking_score: float, overall_bias: str) -> str:
    bias = (overall_bias or "NEUTRAL").upper()
    if tracking_score >= 7.0:
        tier = "Strong"
    elif tracking_score >= 4.0:
        tier = "Neutral"
    else:
        tier = "Weak"
    return f"Pipeline · {bias} · {tier} ({tracking_score}/10)"


def build_ticker_pipeline_board_record(
    ticker: str,
    evaluations: Dict[str, Any],
    unified_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a research-board row from ticker pipeline analyst_evaluations + unified_state."""
    sym = str(ticker or evaluations.get("ticker") or "").upper().strip()
    final = evaluations.get("final_thesis") or {}
    technical = evaluations.get("technical") or {}
    macro = evaluations.get("macro") or {}
    risk = evaluations.get("risk") or {}
    state = unified_state or {}

    tracking_raw = final.get("tracking_score")
    try:
        tracking_score = round(float(tracking_raw), 1) if tracking_raw is not None else None
    except (TypeError, ValueError):
        tracking_score = None

    overall_bias = str(final.get("overall_bias") or "NEUTRAL").upper()
    generated_at = str(evaluations.get("generated_at") or state.get("generated_at") or _now_iso())
    narrative = str(final.get("narrative") or "").strip()
    market = state.get("market_data") or {}
    trend = state.get("trend") or {}

    thesis_grade = _pipeline_thesis_grade(tracking_score) if tracking_score is not None else "Mixed / Research"
    classification = (
        _pipeline_research_classification(tracking_score, overall_bias)
        if tracking_score is not None
        else f"Pipeline · {overall_bias} · Pending"
    )

    tech_grade = "B" if tracking_score is None else ("A" if tracking_score >= 7 else "C" if tracking_score < 4 else "B")

    record: Dict[str, Any] = {
        "ticker": sym,
        "active": True,
        "data_status": "OK" if not (state.get("missing_data") or evaluations.get("missing_fields")) else "WARNING",
        "universe": "ticker_pipeline",
        "company_name": sym,
        "sector": "ETF" if sym in ("QQQ", "SPY", "SMH", "IWM") else "unknown",
        "current_price": market.get("last_close"),
        "trade_bias": overall_bias,
        "setup_label": tech_grade,
        "pipeline_synced_at": _now_iso(),
        "generated_at": generated_at,
        "research_only": True,
        "board_record_exists": True,
        "synthesized_from_artifacts": False,
        "board_source": "ticker_pipeline",
        "ticker_pipeline": {
            "tracking_score": tracking_score,
            "overall_bias": overall_bias,
            "generated_at": generated_at,
            "confidence_level": final.get("confidence_level"),
            "active": True,
        },
        "analyst_reports": {
            "research_board": {
                "final_research_summary": narrative or f"{sym} ticker pipeline synthesis",
                "research_classification": classification,
                "analyst_consensus": overall_bias,
            },
            "technical": {
                "technical_bias": overall_bias,
                "technical_grade": tech_grade,
                "technical_summary": (technical.get("murphy_trend_hierarchy") or {}).get("summary")
                or technical.get("trend_signal")
                or trend.get("classification"),
                "trend_signal": technical.get("trend_signal") or trend.get("classification"),
            },
            "risk": {
                "risk_label": risk.get("risk_profile") or "unknown",
                "estimated_rr": risk.get("reward_to_risk_ratio"),
            },
        },
        "research_board_summary": {
            "final_research_summary": narrative or f"{sym} ticker pipeline synthesis",
            "research_classification": classification,
            "analyst_consensus": overall_bias,
        },
    }
    if tracking_score is not None:
        record["ticker_pipeline_thesis_score"] = round(tracking_score * 10, 1)
        record["ticker_pipeline_thesis_grade"] = thesis_grade
    return record


def sync_ticker_pipeline_to_board(
    ticker: str,
    evaluations: Optional[Dict[str, Any]] = None,
    *,
    unified_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    After ticker analyst network completes, persist board overlay and merge into
    reports/research_board_full_latest.json.
    """
    from src.research.ticker_analyst_network import EVALUATIONS_FILENAME

    sym = str(ticker or "").upper().strip()
    if evaluations is None:
        eval_path = company_dir(sym) / EVALUATIONS_FILENAME
        if not eval_path.exists():
            return {"status": "error", "ticker": sym, "error": "analyst_evaluations_missing"}
        evaluations = json.loads(eval_path.read_text(encoding="utf-8"))

    if unified_state is None:
        state_path = company_dir(sym) / "unified_state.json"
        if state_path.exists():
            try:
                unified_state = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception:
                unified_state = {}
        else:
            unified_state = {}

    record = build_ticker_pipeline_board_record(sym, evaluations, unified_state)
    overlay_path = _save_overlay(sym, record)
    board_path = merge_into_board_export(sym, record)

    return {
        "status": "ok",
        "ticker": sym,
        "board_record_path": str(overlay_path),
        "board_registry_path": board_path,
        "tracking_score": (record.get("ticker_pipeline") or {}).get("tracking_score"),
        "overall_bias": (record.get("ticker_pipeline") or {}).get("overall_bias"),
        "generated_at": record.get("generated_at"),
        "active": record.get("active"),
        "research_only": True,
    }


def merge_into_board_export(ticker: str, record: Dict[str, Any]) -> Optional[str]:
    """Merge record into reports/research_board_full_latest.json (creates file if missing)."""
    latest = REPORTS / "research_board_full_latest.json"
    sym = str(ticker or record.get("ticker") or "").upper().strip()
    try:
        if latest.exists():
            data = json.loads(latest.read_text(encoding="utf-8"))
        else:
            REPORTS.mkdir(parents=True, exist_ok=True)
            data = {"generated_at": _now_iso(), "source": "ticker_pipeline", "records": []}
        records = list(data.get("records") or [])
        replaced = False
        for i, rec in enumerate(records):
            if str(rec.get("ticker", "")).upper() == sym:
                merged = {**rec, **record}
                merged["board_record_exists"] = True
                if record.get("board_source") == "ticker_pipeline":
                    merged["synthesized_from_artifacts"] = False
                else:
                    merged.setdefault("synthesized_from_artifacts", rec.get("synthesized_from_artifacts", True))
                records[i] = merged
                replaced = True
                break
        if not replaced:
            records.append(record)
        records.sort(key=lambda r: str(r.get("ticker") or ""))
        data["records"] = records
        data["record_count"] = len(records)
        data["generated_at"] = _now_iso()
        atomic_write_json(latest, data, indent=2, default=str)
        return str(latest)
    except Exception:
        return None
