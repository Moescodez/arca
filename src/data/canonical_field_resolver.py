"""TV-MIRROR1 — canonical field resolution across providers with period/unit guards."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

MATERIAL_CONFLICT_PCT = 12.0


@dataclass
class ProviderFieldValue:
    provider: str
    value: Any
    period_type: Optional[str] = None  # annual / quarterly / TTM
    fiscal_period: Optional[str] = None
    fiscal_year: Optional[int] = None
    reported_date: Optional[str] = None
    currency: Optional[str] = None
    unit_scale: Optional[str] = None
    source_timestamp: Optional[str] = None
    is_estimate: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "value": self.value,
            "period_type": self.period_type,
            "fiscal_period": self.fiscal_period,
            "fiscal_year": self.fiscal_year,
            "reported_date": self.reported_date,
            "currency": self.currency,
            "unit_scale": self.unit_scale,
            "source_timestamp": self.source_timestamp,
            "is_estimate": self.is_estimate,
        }


@dataclass
class CanonicalFieldResolution:
    canonical_field_name: str
    canonical_value: Any = None
    canonical_source: Optional[str] = None
    selected_reason: str = "missing"
    provider_values: Dict[str, Any] = field(default_factory=dict)
    provider_metadata: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    agreement_status: str = "Missing"
    confidence_score: float = 0.0
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "canonical_field_name": self.canonical_field_name,
            "canonical_value": self.canonical_value,
            "canonical_source": self.canonical_source,
            "selected_reason": self.selected_reason,
            "provider_values": self.provider_values,
            "provider_metadata": self.provider_metadata,
            "agreement_status": self.agreement_status,
            "confidence_score": self.confidence_score,
            "warnings": self.warnings,
        }


def normalize_unit_scale(value: Any, unit_scale: Optional[str]) -> Tuple[Any, Optional[str]]:
    if value is None or unit_scale in (None, "", "raw"):
        return value, unit_scale
    try:
        num = float(value)
    except (TypeError, ValueError):
        return value, unit_scale
    scale = str(unit_scale).lower()
    if scale in ("millions", "m"):
        return num * 1_000_000, "raw"
    if scale in ("thousands", "k"):
        return num * 1_000, "raw"
    if scale in ("billions", "b"):
        return num * 1_000_000_000, "raw"
    return num, unit_scale


def detect_period_mismatch(meta_a: Dict[str, Any], meta_b: Dict[str, Any]) -> Optional[str]:
    pa = meta_a.get("period_type")
    pb = meta_b.get("period_type")
    if pa and pb and pa != pb:
        return f"period_type mismatch: {pa} vs {pb}"
    ra = meta_a.get("reported_date")
    fb = meta_b.get("fiscal_period")
    if ra and fb and str(ra) == str(fb):
        return "reported_date equals fiscal_period — likely mixed semantics"
    ea = meta_a.get("is_estimate")
    eb = meta_b.get("is_estimate")
    if ea != eb and ea is not None and eb is not None:
        return "estimate vs actual mixed"
    return None


def _numeric_conflict(values: Dict[str, Any], tolerance_pct: float = MATERIAL_CONFLICT_PCT) -> bool:
    nums: List[float] = []
    for v in values.values():
        try:
            nums.append(float(v))
        except (TypeError, ValueError):
            continue
    if len(nums) < 2:
        return False
    base = nums[0]
    if base == 0:
        return any(abs(n) > 0 for n in nums[1:])
    return any(abs(n - base) / abs(base) * 100.0 > tolerance_pct for n in nums[1:])


def resolve_canonical_field(
    field_name: str,
    provider_entries: List[ProviderFieldValue],
    *,
    source_priority: Optional[List[str]] = None,
) -> CanonicalFieldResolution:
    """Choose one canonical value; never overwrite stronger confirmed value silently."""
    res = CanonicalFieldResolution(canonical_field_name=field_name)
    if not provider_entries:
        res.agreement_status = "Missing"
        res.selected_reason = "no_provider_values"
        return res

    normalized: List[ProviderFieldValue] = []
    for entry in provider_entries:
        val, scale = normalize_unit_scale(entry.value, entry.unit_scale)
        copy = ProviderFieldValue(
            provider=entry.provider,
            value=val,
            period_type=entry.period_type,
            fiscal_period=entry.fiscal_period,
            fiscal_year=entry.fiscal_year,
            reported_date=entry.reported_date,
            currency=entry.currency,
            unit_scale=scale,
            source_timestamp=entry.source_timestamp,
            is_estimate=entry.is_estimate,
        )
        normalized.append(copy)
        res.provider_values[entry.provider] = val
        res.provider_metadata[entry.provider] = {
            k: v for k, v in copy.to_dict().items() if k not in ("provider", "value")
        }

    for i, a in enumerate(normalized):
        for b in normalized[i + 1 :]:
            mismatch = detect_period_mismatch(a.to_dict(), b.to_dict())
            if mismatch:
                res.warnings.append(f"{field_name}: {mismatch}")

    priority = source_priority or [e.provider for e in normalized]
    chosen: Optional[ProviderFieldValue] = None
    for src in priority:
        for entry in normalized:
            if entry.provider == src and entry.value is not None:
                chosen = entry
                break
        if chosen:
            break
    if chosen is None:
        for entry in normalized:
            if entry.value is not None:
                chosen = entry
                break

    if chosen is None:
        res.agreement_status = "Missing"
        res.selected_reason = "all_null"
        return res

    res.canonical_value = chosen.value
    res.canonical_source = chosen.provider
    res.selected_reason = f"priority_source:{chosen.provider}"

    non_null = {e.provider: e.value for e in normalized if e.value is not None}
    if len(non_null) == 1:
        res.agreement_status = "Single Source"
        res.confidence_score = 55.0
    elif _numeric_conflict(non_null):
        res.agreement_status = "Conflict"
        res.confidence_score = 35.0
        res.warnings.append(f"{field_name}: material provider disagreement")
    else:
        res.agreement_status = "Confirmed"
        res.confidence_score = 85.0

    return res


def resolve_field_group(
    field_names: List[str],
    provider_payloads: Dict[str, Dict[str, Any]],
    *,
    source_priority: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Resolve many fields for one group."""
    resolutions: Dict[str, Any] = {}
    missing: List[str] = []
    conflicts: List[str] = []
    single_source: List[str] = []

    for fname in field_names:
        entries: List[ProviderFieldValue] = []
        for provider, payload in provider_payloads.items():
            if fname not in payload:
                continue
            meta = payload.get("_meta") or {}
            field_meta = (meta.get("fields") or {}).get(fname) or {}
            entries.append(
                ProviderFieldValue(
                    provider=provider,
                    value=payload.get(fname),
                    period_type=field_meta.get("period_type"),
                    fiscal_period=field_meta.get("fiscal_period"),
                    fiscal_year=field_meta.get("fiscal_year"),
                    reported_date=field_meta.get("reported_date"),
                    currency=field_meta.get("currency"),
                    unit_scale=field_meta.get("unit_scale"),
                    source_timestamp=field_meta.get("source_timestamp"),
                    is_estimate=bool(field_meta.get("is_estimate")),
                )
            )
        resolution = resolve_canonical_field(fname, entries, source_priority=source_priority)
        resolutions[fname] = resolution.to_dict()
        if resolution.canonical_value is None:
            missing.append(fname)
        elif resolution.agreement_status == "Conflict":
            conflicts.append(fname)
        elif resolution.agreement_status == "Single Source":
            single_source.append(fname)

    scores = [r.get("confidence_score", 0) for r in resolutions.values()]
    avg_conf = round(sum(scores) / len(scores), 2) if scores else 0.0

    return {
        "canonical_values": {k: v.get("canonical_value") for k, v in resolutions.items()},
        "field_resolutions": resolutions,
        "missing_fields": missing,
        "conflicting_fields": conflicts,
        "single_source_fields": single_source,
        "confidence_score": avg_conf,
        "freshness_score": avg_conf,
    }
