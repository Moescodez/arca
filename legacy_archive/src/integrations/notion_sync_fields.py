"""
Derived Notion sync fields — computed at export time from scan records.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


def normalize_manual_review_priority(value: Any) -> str:
    """Title-case values so Notion view filters (e.g. High Priority) match."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    mapping = {
        "high": "High",
        "medium-high": "Medium-High",
        "medium": "Medium",
        "low": "Low",
    }
    return mapping.get(raw.lower(), raw)


def resolve_source_confidence_score(record: Dict[str, Any]) -> Optional[float]:
    """Numeric source confidence for Notion `source_confidence_score` property."""
    raw = record.get("source_confidence_score")
    if raw is not None and str(raw).strip() != "":
        try:
            return round(float(raw), 1)
        except (TypeError, ValueError):
            pass
    label = str(record.get("source_confidence_label") or record.get("research_board_data_confidence") or "").strip()
    label_map = {"High": 85.0, "Medium": 60.0, "Low": 35.0, "Insufficient": 10.0}
    if label in label_map:
        return label_map[label]
    return None


def derive_notion_sync_status(record: Dict[str, Any]) -> str:
    """
    Row workflow status for Notion Daily Review view.

    Filter: status is Review OR manual_review_priority is High
    """
    priority = str(record.get("manual_review_priority") or "").lower()
    classification = str(record.get("research_classification") or "")
    tier = str(record.get("opportunity_tier") or "")

    if priority in ("high", "medium-high"):
        return "Review"
    if "Needs More Confirmation" in classification:
        return "Review"
    if str(record.get("manual_verification_needed")).lower() in ("true", "yes", "1"):
        return "Review"
    if tier == "Trade-Ready Opportunities":
        return "Review"
    if "Avoid" in classification or "Poor Evidence" in classification:
        return "Reference"
    return "Active"


def is_etf_or_leveraged_row(row: Dict[str, Any]) -> bool:
    """True when fundamentals desk marks ETF / leveraged (null not invented)."""
    label = str(row.get("fundamentals_label") or "")
    if "ETF" in label or "Foundation N/A" in label:
        return True
    ticker = str(row.get("ticker") or "").upper()
    return ticker in {"SOXL", "SOXS", "TQQQ", "SQQQ", "SPXL", "SPXS", "SOXX", "SMH", "LABU", "LABD"}
