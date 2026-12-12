"""
Phase L4 — Research Board flat export (Excel sheet + Notion-ready CSV).

Uses existing analyst_reports / research_board fields only — no new scoring.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.integrations.notion_sync_fields import (
    derive_notion_sync_status,
    normalize_manual_review_priority,
    resolve_source_confidence_score,
)

RESEARCH_BOARD_EXPORT_COLUMNS: Tuple[str, ...] = (
    "ticker",
    "universe",
    "category",
    "sector",
    "theme",
    "research_classification",
    "analyst_consensus",
    "fundamentals_label",
    "fundamentals_score",
    "technical_grade",
    "technical_score",
    "technical_bias",
    "catalyst_label",
    "catalyst_score",
    "move_driver",
    "backtest_edge_label",
    "options_label",
    "risk_label",
    "key_strengths",
    "key_risks",
    "confirmation_needed",
    "questions_to_answer_before_deciding",
    "final_research_summary",
    "generated_at",
    "top_fundamental_strengths",
    "top_fundamental_risks",
    "missing_fundamental_inputs",
    "fundamentals_confidence_explanation",
    "top_technical_strengths",
    "top_technical_risks",
    "missing_technical_inputs",
    "technical_confidence_explanation",
    "top_catalyst_strengths",
    "top_catalyst_risks",
    "missing_catalyst_inputs",
    "catalyst_confidence_explanation",
    "watch_reason",
    "what_would_improve_setup",
    "next_manual_check",
    "manual_review_priority",
    "status",
    "research_board_confidence_label",
    "fundamentals_confidence_label",
    "catalyst_confidence_label",
    "source_confidence_label",
    "source_confidence_score",
    "source_agreement_status",
    "ohlcv_source",
    "price_source",
    "cache_used",
    "manual_verification_needed",
)

CSV_TEXT_MAX_LEN = 480
JSON_EXPORT_PREFIX = "research_board_full"

TECHNICAL_EVIDENCE_EXPORT_COLUMNS: Tuple[str, ...] = (
    "ticker",
    "category",
    "score",
    "weight",
    "evidence",
    "missing_data",
    "warning",
)

FUNDAMENTALS_EVIDENCE_EXPORT_COLUMNS: Tuple[str, ...] = (
    "ticker",
    "category",
    "score",
    "weight",
    "evidence",
    "missing_data",
    "warning",
)

CATALYST_EVIDENCE_EXPORT_COLUMNS: Tuple[str, ...] = (
    "ticker",
    "category",
    "score",
    "weight",
    "evidence",
    "missing_data",
    "warning",
)

CSV_EXPORT_PREFIX = "research_board_export"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _flat_text(value: Any, *, max_len: Optional[int] = None) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value if v is not None and str(v).strip()]
        text = "; ".join(parts)
    else:
        text = str(value).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def _board_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("research_board_summary") or (
        (record.get("analyst_reports") or {}).get("research_board") or {}
    )


def ensure_analyst_reports(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach analyst_reports when missing — does not re-run opportunity scoring."""
    reports = record.get("analyst_reports") or {}
    if reports.get("research_board") or record.get("research_board_summary"):
        return record
    from src.opportunity.analyst_reports import enrich_analyst_reports

    return {**record, **enrich_analyst_reports(dict(record))}


def research_board_row(
    record: Dict[str, Any],
    category: str,
    *,
    generated_at: Optional[str] = None,
) -> Dict[str, str]:
    """One flat export row; safe when desk fields are missing."""
    from configs.research_labels import display_setup_grade

    rec = ensure_analyst_reports(record)
    board = _board_payload(rec)
    reports = rec.get("analyst_reports") or {}
    fund = reports.get("fundamentals") or {}
    tech = reports.get("technical") or {}
    bt = reports.get("backtest") or {}
    cat = reports.get("catalyst_quartr") or {}
    opts = reports.get("options") or {}
    risk = reports.get("risk") or {}

    fund_score = fund.get("fundamentals_score") or rec.get("company_evaluation_score")
    tech_score = (
        tech.get("technical_score")
        or tech.get("technical_composite_score")
        or rec.get("technical_composite_score")
    )
    cat_score = cat.get("catalyst_score") or rec.get("catalyst_composite_score")
    setup = tech.get("technical_grade") or rec.get("setup_label")

    return {
        "ticker": _flat_text(rec.get("ticker")),
        "universe": _flat_text(rec.get("universe") or rec.get("universe_label")),
        "category": _flat_text(category or rec.get("category")),
        "sector": _flat_text(rec.get("sector")),
        "theme": _flat_text(rec.get("theme")),
        "research_classification": _flat_text(board.get("research_classification")),
        "analyst_consensus": _flat_text(board.get("analyst_consensus"), max_len=120),
        "fundamentals_label": _flat_text(
            fund.get("foundation_label")
            or fund.get("company_label")
            or rec.get("fundamentals_foundation_label")
            or rec.get("company_evaluation_label")
        ),
        "fundamentals_score": _flat_text(fund_score),
        "technical_grade": _flat_text(display_setup_grade(setup)),
        "technical_score": _flat_text(tech_score),
        "technical_bias": _flat_text(tech.get("technical_bias") or rec.get("trade_bias")),
        "catalyst_label": _flat_text(cat.get("catalyst_label") or rec.get("catalyst_type")),
        "catalyst_score": _flat_text(cat_score),
        "move_driver": _flat_text(cat.get("move_driver") or rec.get("likely_move_driver")),
        "backtest_edge_label": _flat_text(
            bt.get("backtest_edge_label") or rec.get("historical_dependability_label")
        ),
        "options_label": _flat_text(opts.get("options_label") or rec.get("options_label")),
        "risk_label": _flat_text(rec.get("risk_label") or risk.get("risk_label") or rec.get("risk_status")),
        "key_strengths": _flat_text(board.get("key_strengths"), max_len=CSV_TEXT_MAX_LEN),
        "key_risks": _flat_text(board.get("key_risks"), max_len=CSV_TEXT_MAX_LEN),
        "confirmation_needed": _flat_text(board.get("confirmation_needed"), max_len=200),
        "questions_to_answer_before_deciding": _flat_text(
            board.get("questions_to_answer_before_deciding"),
            max_len=CSV_TEXT_MAX_LEN,
        ),
        "final_research_summary": _flat_text(
            board.get("final_research_summary"),
            max_len=CSV_TEXT_MAX_LEN,
        ),
        "generated_at": generated_at or "",
        "top_fundamental_strengths": _flat_text(fund.get("top_fundamental_strengths")),
        "top_fundamental_risks": _flat_text(fund.get("top_fundamental_risks")),
        "missing_fundamental_inputs": _flat_text(fund.get("missing_fundamental_inputs")),
        "fundamentals_confidence_explanation": _flat_text(
            fund.get("confidence_explanation"),
            max_len=CSV_TEXT_MAX_LEN,
        ),
        "top_technical_strengths": _flat_text(tech.get("top_technical_strengths")),
        "top_technical_risks": _flat_text(tech.get("top_technical_risks")),
        "missing_technical_inputs": _flat_text(tech.get("missing_technical_inputs")),
        "technical_confidence_explanation": _flat_text(
            tech.get("technical_confidence_explanation") or tech.get("confidence_explanation"),
            max_len=CSV_TEXT_MAX_LEN,
        ),
        "top_catalyst_strengths": _flat_text(cat.get("top_catalyst_strengths") or cat.get("catalyst_strengths")),
        "top_catalyst_risks": _flat_text(cat.get("top_catalyst_risks") or cat.get("catalyst_risks")),
        "missing_catalyst_inputs": _flat_text(cat.get("missing_catalyst_inputs")),
        "catalyst_confidence_explanation": _flat_text(
            cat.get("catalyst_confidence_explanation"),
            max_len=CSV_TEXT_MAX_LEN,
        ),
        "watch_reason": _flat_text(rec.get("watch_reason"), max_len=CSV_TEXT_MAX_LEN),
        "what_would_improve_setup": _flat_text(rec.get("what_would_improve_setup"), max_len=200),
        "next_manual_check": _flat_text(rec.get("next_manual_check"), max_len=200),
        "manual_review_priority": _flat_text(normalize_manual_review_priority(rec.get("manual_review_priority"))),
        "status": _flat_text(derive_notion_sync_status(rec)),
        "research_board_confidence_label": _flat_text(rec.get("research_board_confidence_label")),
        "fundamentals_confidence_label": _flat_text(rec.get("fundamentals_confidence_label")),
        "catalyst_confidence_label": _flat_text(rec.get("catalyst_confidence_label")),
        "source_confidence_label": _flat_text(rec.get("source_confidence_label") or rec.get("research_board_data_confidence")),
        "source_confidence_score": _flat_text(resolve_source_confidence_score(rec)),
        "source_agreement_status": _flat_text(rec.get("source_agreement_status")),
        "ohlcv_source": _flat_text(rec.get("ohlcv_source")),
        "price_source": _flat_text(rec.get("price_source") or rec.get("price_basis")),
        "cache_used": _flat_text(rec.get("cache_used")),
        "manual_verification_needed": _flat_text(rec.get("manual_verification_needed")),
    }


def catalyst_evidence_rows_from_records(
    records: Sequence[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Flatten O2 catalyst evidence for Excel (one row per ticker × category)."""
    rows: List[Dict[str, str]] = []
    for record in records:
        rec = ensure_analyst_reports(record)
        ticker = _flat_text(rec.get("ticker"))
        evidence = (rec.get("analyst_reports") or {}).get("catalyst_quartr", {}).get(
            "catalyst_evidence"
        ) or []
        for row in evidence:
            rows.append(
                {
                    "ticker": ticker,
                    "category": _flat_text(row.get("category")),
                    "score": _flat_text(row.get("score")),
                    "weight": _flat_text(row.get("weight")),
                    "evidence": _flat_text(row.get("evidence")),
                    "missing_data": "YES" if row.get("missing_data") else "NO",
                    "warning": _flat_text(row.get("warning")),
                }
            )
    return rows


def technical_evidence_rows_from_records(
    records: Sequence[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Flatten N2 technical evidence for Excel (one row per ticker × category)."""
    rows: List[Dict[str, str]] = []
    for record in records:
        rec = ensure_analyst_reports(record)
        ticker = _flat_text(rec.get("ticker"))
        evidence = (rec.get("analyst_reports") or {}).get("technical", {}).get(
            "technical_evidence"
        ) or []
        for row in evidence:
            rows.append(
                {
                    "ticker": ticker,
                    "category": _flat_text(row.get("category")),
                    "score": _flat_text(row.get("score")),
                    "weight": _flat_text(row.get("weight")),
                    "evidence": _flat_text(row.get("evidence")),
                    "missing_data": "YES" if row.get("missing_data") else "NO",
                    "warning": _flat_text(row.get("warning")),
                }
            )
    return rows


def fundamentals_evidence_rows_from_records(
    records: Sequence[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Flatten M2 evidence tables for Excel (one row per ticker × category)."""
    rows: List[Dict[str, str]] = []
    for record in records:
        rec = ensure_analyst_reports(record)
        ticker = _flat_text(rec.get("ticker"))
        evidence = (rec.get("analyst_reports") or {}).get("fundamentals", {}).get(
            "fundamentals_evidence"
        ) or []
        for row in evidence:
            rows.append(
                {
                    "ticker": ticker,
                    "category": _flat_text(row.get("category")),
                    "score": _flat_text(row.get("score")),
                    "weight": _flat_text(row.get("weight")),
                    "evidence": _flat_text(row.get("evidence")),
                    "missing_data": "YES" if row.get("missing_data") else "NO",
                    "warning": _flat_text(row.get("warning")),
                }
            )
    return rows


def research_board_rows_from_records(
    records: Sequence[Dict[str, Any]],
    *,
    generated_at: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Expand categories; one row per ticker + category."""
    ts = generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rows: List[Dict[str, str]] = []
    seen: set = set()
    for record in records:
        if not record:
            continue
        ticker = record.get("ticker")
        categories = record.get("categories") or []
        if not categories:
            primary = record.get("category") or record.get("default_category") or "Custom Watchlist"
            categories = [primary]
        for category in categories:
            key = (ticker, category)
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                research_board_row(
                    ensure_analyst_reports(dict(record)),
                    str(category),
                    generated_at=ts,
                )
            )
    return rows


def export_research_board_json(
    records: Sequence[Dict[str, Any]],
    *,
    output_dir: Optional[str] = None,
    timestamp: Optional[str] = None,
    source_watchlist: Optional[str] = None,
    full_cycle_id: Optional[str] = None,
) -> str:
    """Write full ranked records with analyst_reports for archival review."""
    root = _repo_root()
    out = Path(output_dir) if output_dir else root / "reports"
    out.mkdir(parents=True, exist_ok=True)
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"{JSON_EXPORT_PREFIX}_{ts}.json"
    enriched = [ensure_analyst_reports(dict(r)) for r in records if r]
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "record_count": len(enriched),
        "source_watchlist": source_watchlist,
        "full_cycle_id": full_cycle_id,
        "records": enriched,
    }
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest = out / "research_board_full_latest.json"
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


def export_research_board_csv(
    records: Sequence[Dict[str, Any]],
    *,
    output_dir: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> str:
    """Write Notion-ready flat CSV under reports/."""
    root = _repo_root()
    out = Path(output_dir) if output_dir else root / "reports"
    out.mkdir(parents=True, exist_ok=True)
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"{CSV_EXPORT_PREFIX}_{ts}.csv"

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rows = research_board_rows_from_records(records, generated_at=generated_at)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(RESEARCH_BOARD_EXPORT_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in RESEARCH_BOARD_EXPORT_COLUMNS})

    return str(path)


def find_latest_watchlist_path(outputs_dir: Optional[Path] = None) -> Optional[Path]:
    from configs.branding import WATCHLIST_JSON_PREFIX

    base = outputs_dir or (_repo_root() / "outputs")
    if not base.exists():
        return None
    candidates = sorted(
        base.glob(f"{WATCHLIST_JSON_PREFIX}_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def load_records_from_watchlist(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("watchlist") or []
    if records:
        return list(records)
    flat: List[Dict[str, Any]] = []
    for group_rows in (data.get("watchlist_by_group") or {}).values():
        flat.extend(group_rows or [])
    return flat


def find_latest_research_board_json(reports_dir: Optional[Path] = None) -> Optional[Path]:
    base = reports_dir or (_repo_root() / "reports")
    if not base.exists():
        return None
    candidates = sorted(
        base.glob(f"{JSON_EXPORT_PREFIX}_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def load_records_from_full_json(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("records") or [])


def merge_records_into_board_file(
    board_path: str | Path,
    updates: Sequence[Dict[str, Any]],
) -> str:
    """Merge updated scan records (e.g. after risk plans) into research board JSON."""
    path = Path(board_path)
    if not path.exists() or not updates:
        return str(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    existing = list(data.get("records") or [])
    by_ticker = {str(r.get("ticker", "")).upper(): dict(r) for r in existing if r.get("ticker")}
    for upd in updates:
        sym = str(upd.get("ticker") or "").upper()
        if not sym:
            continue
        by_ticker[sym] = {**by_ticker.get(sym, {}), **upd}
    merged = sorted(by_ticker.values(), key=lambda r: str(r.get("ticker") or ""))
    payload = {**data, "records": merged, "record_count": len(merged)}
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest = path.parent / "research_board_full_latest.json"
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


def _records_need_ranking(records: Sequence[Dict[str, Any]]) -> bool:
    if not records:
        return False
    sample = records[0]
    return not (
        sample.get("watch_reason")
        and sample.get("manual_review_priority")
        and (sample.get("analyst_reports") or {}).get("research_board")
    )


def _watchlist_session_id(path: Path) -> str:
    """Extract YYYYMMDD_HHMMSS from opportunity_watchlist_*.json filename."""
    stem = path.stem
    prefix = "opportunity_watchlist_"
    if stem.startswith(prefix):
        return stem[len(prefix) :]
    return ""


def _should_prefer_watchlist_over_board(
    watchlist_path: Path,
    full_json_path: Path,
) -> bool:
    """
    Pick the fresher scan lineage, not board file mtime.

    sync-board-enrichment touches the board JSON after a scan without updating
    source_watchlist — file mtime alone would keep stale No Trade grades.
    """
    if not watchlist_path.exists():
        return False
    if not full_json_path.exists():
        return True

    try:
        data = json.loads(full_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True

    src = str(data.get("source_watchlist") or "").strip()
    if not src:
        wl_sess = _watchlist_session_id(watchlist_path)
        return bool(wl_sess) or watchlist_path.stat().st_mtime >= full_json_path.stat().st_mtime

    src_path = Path(src)
    wl_sess = _watchlist_session_id(watchlist_path)
    src_sess = _watchlist_session_id(src_path)
    if wl_sess and src_sess:
        return wl_sess > src_sess
    if src_path.exists():
        return watchlist_path.stat().st_mtime > src_path.stat().st_mtime
    return watchlist_path.stat().st_mtime >= full_json_path.stat().st_mtime


def export_research_board_from_latest_watchlist(
    *,
    output_dir: Optional[str] = None,
) -> Tuple[str, str, str]:
    """
    Export CSV + full JSON from the newest ranked scan output.

    Prefers the latest research_board_full JSON (post-rank pipeline). Falls back to
    opportunity watchlist JSON and re-runs rank_opportunities when rows are raw scan only.

    Returns (csv_path, source_watchlist_path, json_path).
    """
    watchlist_path = find_latest_watchlist_path()
    full_json_path = find_latest_research_board_json(
        Path(output_dir) if output_dir else None
    )

    source_path: Optional[Path] = None
    records: List[Dict[str, Any]] = []

    if full_json_path and watchlist_path:
        use_json = not _should_prefer_watchlist_over_board(watchlist_path, full_json_path)
    else:
        use_json = bool(full_json_path)

    if use_json and full_json_path:
        records = load_records_from_full_json(full_json_path)
        source_path = full_json_path
    elif watchlist_path:
        records = load_records_from_watchlist(watchlist_path)
        source_path = watchlist_path
    else:
        raise FileNotFoundError(
            "No opportunity watchlist or research_board_full JSON found. Run scan-universe first."
        )

    if _records_need_ranking(records):
        from src.opportunity.scoring import rank_opportunities

        records = rank_opportunities(list(records))

    csv_path = export_research_board_csv(records, output_dir=output_dir)
    json_path = export_research_board_json(
        records,
        output_dir=output_dir,
        source_watchlist=str(source_path),
    )
    return csv_path, str(source_path), json_path
