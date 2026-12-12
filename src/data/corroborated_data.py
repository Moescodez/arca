"""
DATAEDGE1 — Corroborated data point model for multi-source fields.
Never collapses source values without storing provenance.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


AGREEMENT_STATUSES = ("Confirmed", "Minor Difference", "Conflict", "Single Source", "Missing")


@dataclass
class CorroboratedDataPoint:
    field_name: str
    ticker: str
    canonical_value: Any = None
    canonical_source: str = ""
    sources_checked: List[str] = field(default_factory=list)
    source_values: Dict[str, Any] = field(default_factory=dict)
    source_timestamps: Dict[str, str] = field(default_factory=dict)
    agreement_status: str = "Missing"
    confidence_score: float = 0.0
    stale_sources: List[str] = field(default_factory=list)
    failed_sources: List[str] = field(default_factory=list)
    selected_reason: str = ""
    manual_review_required: bool = False
    warning: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _numeric_values(source_values: Dict[str, Any]) -> List[float]:
    out: List[float] = []
    for v in source_values.values():
        if v is None:
            continue
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def build_corroborated_point(
    *,
    field_name: str,
    ticker: str,
    source_values: Dict[str, Any],
    source_timestamps: Optional[Dict[str, str]] = None,
    failed_sources: Optional[List[str]] = None,
    stale_sources: Optional[List[str]] = None,
    tolerance_pct: float = 1.5,
    conflict_pct: float = 3.0,
    critical_for_hc: bool = False,
) -> CorroboratedDataPoint:
    """Build a corroborated point from raw multi-source values."""
    ts = source_timestamps or {}
    failed = list(failed_sources or [])
    stale = list(stale_sources or [])
    checked = list(source_values.keys()) + failed

    present = {k: v for k, v in source_values.items() if v is not None and str(v).strip() != ""}
    if not present:
        return CorroboratedDataPoint(
            field_name=field_name,
            ticker=ticker.upper(),
            sources_checked=checked,
            source_values=dict(source_values),
            source_timestamps=ts,
            agreement_status="Missing",
            confidence_score=0.0,
            failed_sources=failed,
            stale_sources=stale,
            selected_reason="No source returned a value",
            manual_review_required=True,
            warning="Missing data — not scored",
        )

    nums = _numeric_values(present)
    canonical_source = next(iter(present))
    canonical_value = present[canonical_source]

    if len(present) == 1:
        status = "Single Source"
        conf = 45.0 if critical_for_hc else 55.0
        reason = f"Only {canonical_source} provided value"
        manual = critical_for_hc
        warning = "Single Source / Manual Review Required" if critical_for_hc else ""
    elif len(nums) >= 2:
        lo, hi = min(nums), max(nums)
        mid = (lo + hi) / 2.0 if (lo + hi) else lo
        spread_pct = abs(hi - lo) / abs(mid) * 100.0 if mid else 0.0
        if spread_pct <= tolerance_pct:
            status = "Confirmed"
            conf = 90.0
            reason = f"Sources agree within {tolerance_pct}%"
            manual = False
            warning = ""
        elif spread_pct <= conflict_pct:
            status = "Minor Difference"
            conf = 70.0
            reason = f"Minor spread {spread_pct:.2f}% between sources"
            manual = critical_for_hc
            warning = "Minor source difference — verify if critical"
        else:
            status = "Conflict"
            conf = 25.0
            reason = f"Material spread {spread_pct:.2f}% between sources"
            manual = True
            warning = "Source conflict — manual review required"
        canonical_value = round(mid, 4) if mid else canonical_value
        canonical_source = "consensus"
    else:
        status = "Single Source"
        conf = 50.0
        reason = "Non-numeric values — single comparable source"
        manual = True
        warning = "Non-numeric field — manual review"

    if stale:
        conf = max(0.0, conf - 10.0 * len(stale))
        warning = (warning + "; stale sources: " + ", ".join(stale)).strip("; ")

    return CorroboratedDataPoint(
        field_name=field_name,
        ticker=ticker.upper(),
        canonical_value=canonical_value,
        canonical_source=canonical_source,
        sources_checked=checked,
        source_values=dict(source_values),
        source_timestamps=ts or {k: _now_iso() for k in present},
        agreement_status=status,
        confidence_score=round(conf, 1),
        stale_sources=stale,
        failed_sources=failed,
        selected_reason=reason,
        manual_review_required=manual,
        warning=warning,
    )


def corroborated_points_to_dict(points: List[CorroboratedDataPoint]) -> List[Dict[str, Any]]:
    return [p.to_dict() for p in points]
