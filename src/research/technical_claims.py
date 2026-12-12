"""Fail-closed claim envelopes for current saved technical observations.

The helpers in this module do not calculate indicators or infer missing market
facts.  They only serialize values already present in the canonical per-ticker
technical and pattern artifacts.  Every emitted claim is bound to an
observation time, an inspectable JSON pointer, and a content digest.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Any, Mapping


SCHEMA_VERSION = "thesisforge_current_technical_claims_v1"


def _canonical_sha256(value: Any) -> str | None:
    try:
        encoded = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _timestamp(value: Any) -> str | None:
    """Return an inspectable ISO-like source timestamp, never the current time."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def _source_provenance(
    *,
    ticker: str,
    artifact_name: str,
    artifact: Mapping[str, Any],
    artifact_sha256: str,
    hash_method: str,
    timeframe: str,
) -> dict[str, Any]:
    return {
        "source_identity": "saved_ticker_research_artifact",
        "artifact": artifact_name,
        "artifact_ticker": str(artifact.get("ticker") or ticker).upper(),
        "source_status": str(artifact.get("source_status") or "unattested_local_artifact"),
        "timeframe": timeframe,
        "artifact_sha256": artifact_sha256,
        "artifact_hash_method": hash_method,
    }


def _claim(
    *,
    ticker: str,
    claim_type: str,
    claim_text: str,
    value: Any,
    direction: str,
    observed_at: str,
    timeframe: str,
    evidence_ref: str,
    provenance: Mapping[str, Any],
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "ticker": ticker,
        "claim_type": claim_type,
        "claim_text": claim_text,
        "value": value,
        "direction": direction,
        "observed_at": observed_at,
        "timeframe": timeframe,
        "evidence_ref": evidence_ref,
        "provenance": dict(provenance),
        "limitations": list(limitations or []),
        "research_only": True,
    }
    digest = _canonical_sha256(body)
    if digest is None:
        raise ValueError("claim content is not canonically serializable")
    body["content_sha256"] = digest
    body["claim_id"] = f"{claim_type}:{digest[:16]}"
    return body


def _artifact_digest(
    artifact: Mapping[str, Any],
    *,
    supplied_sha256: str | None,
) -> tuple[str | None, str]:
    supplied = str(supplied_sha256 or "").lower()
    if len(supplied) == 64 and all(char in "0123456789abcdef" for char in supplied):
        return supplied, "raw_file_sha256"
    return _canonical_sha256(artifact), "canonical_json_sha256"


def _select_technical_frame(artifact: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    frames = artifact.get("timeframes")
    if not isinstance(frames, Mapping) or not frames:
        return None
    preferred = [str(artifact.get("strongest_timeframe") or ""), "1D"]
    preferred.extend(sorted(str(key) for key in frames))
    for timeframe in dict.fromkeys(key for key in preferred if key):
        frame = frames.get(timeframe)
        if not isinstance(frame, Mapping):
            continue
        if str(frame.get("status") or "ok").lower() not in {"ok", "data_ok"}:
            continue
        return timeframe, frame
    return None


def _metric_claims(
    ticker: str,
    artifact: Mapping[str, Any],
    *,
    supplied_sha256: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, str]]:
    claims: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    coverage = {"rsi_14": "unavailable", "vwap": "unavailable", "relative_volume": "unavailable"}
    artifact_ticker = str(artifact.get("ticker") or ticker).upper()
    if artifact_ticker != ticker:
        reason = f"artifact ticker {artifact_ticker} does not match {ticker}"
        return claims, [
            {"claim_type": claim_type, "reason": reason, "source": "technicals.json"}
            for claim_type in coverage
        ], coverage

    digest, hash_method = _artifact_digest(artifact, supplied_sha256=supplied_sha256)
    selected = _select_technical_frame(artifact)
    if digest is None or selected is None:
        reason = "technical artifact is not hashable" if digest is None else "no usable technical timeframe"
        return claims, [
            {"claim_type": claim_type, "reason": reason, "source": "technicals.json"}
            for claim_type in coverage
        ], coverage

    timeframe, frame = selected
    observed_at = _timestamp(frame.get("bar_date") or artifact.get("evidence_as_of"))
    provenance = _source_provenance(
        ticker=ticker,
        artifact_name="technicals.json",
        artifact=artifact,
        artifact_sha256=digest,
        hash_method=hash_method,
        timeframe=timeframe,
    )
    if observed_at is None:
        return claims, [
            {
                "claim_type": claim_type,
                "reason": "source observation timestamp is missing or invalid",
                "source": "technicals.json",
            }
            for claim_type in coverage
        ], coverage

    momentum = frame.get("momentum") if isinstance(frame.get("momentum"), Mapping) else {}
    rsi = _finite_number(momentum.get("rsi_14"))
    if rsi is None:
        gaps.append({"claim_type": "rsi_14", "reason": "rsi_14 is unavailable", "source": "technicals.json"})
    else:
        if rsi >= 70:
            direction = "overbought_zone"
        elif rsi <= 30:
            direction = "oversold_zone"
        elif rsi >= 50:
            direction = "above_midline"
        else:
            direction = "below_midline"
        slope = _finite_number(momentum.get("rsi_slope"))
        value = {"rsi_14": rsi}
        if slope is not None:
            value["rsi_slope"] = slope
            value["slope_direction"] = "rising" if slope > 0 else "falling" if slope < 0 else "flat"
        claims.append(
            _claim(
                ticker=ticker,
                claim_type="rsi_14",
                claim_text=f"RSI(14) is {rsi:.2f} ({direction.replace('_', ' ')}).",
                value=value,
                direction=direction,
                observed_at=observed_at,
                timeframe=timeframe,
                evidence_ref=f"technicals.json#/timeframes/{timeframe}/momentum",
                provenance=provenance,
            )
        )
        coverage["rsi_14"] = "available"

    vwap_block = frame.get("vwap") if isinstance(frame.get("vwap"), Mapping) else {}
    vwap = _finite_number(vwap_block.get("value"))
    price = _finite_number(frame.get("price"))
    vwap_observed_at = _timestamp(vwap_block.get("anchor_end")) or observed_at
    if vwap is None or price is None or vwap_block.get("available") is False:
        gaps.append({"claim_type": "vwap", "reason": "VWAP value or reference price is unavailable", "source": "technicals.json"})
    else:
        direction = "above_vwap" if price > vwap else "below_vwap" if price < vwap else "at_vwap"
        measurement_type = str(vwap_block.get("measurement_type") or "unspecified_bar_vwap")
        limitations = []
        if vwap_block.get("trade_level_order_flow") is not True:
            limitations.append("Aggregate-bar VWAP proxy; not trade-level order flow.")
        claims.append(
            _claim(
                ticker=ticker,
                claim_type="vwap",
                claim_text=(
                    f"Reference price {price:.2f} is {direction.replace('_', ' ')} "
                    f"{measurement_type} {vwap:.2f}."
                ),
                value={
                    "vwap": vwap,
                    "reference_price": price,
                    "measurement_type": measurement_type,
                    "source_method": vwap_block.get("source_method"),
                    "evidence_class": vwap_block.get("evidence_class"),
                },
                direction=direction,
                observed_at=vwap_observed_at,
                timeframe=timeframe,
                evidence_ref=f"technicals.json#/timeframes/{timeframe}/vwap",
                provenance=provenance,
                limitations=limitations,
            )
        )
        coverage["vwap"] = "available"

    volume = frame.get("volume") if isinstance(frame.get("volume"), Mapping) else {}
    relative_volume = _finite_number(volume.get("relative_volume"))
    if relative_volume is None:
        gaps.append({"claim_type": "relative_volume", "reason": "relative_volume is unavailable", "source": "technicals.json"})
    else:
        direction = (
            "above_average"
            if relative_volume > 1
            else "below_average"
            if relative_volume < 1
            else "at_average"
        )
        value: dict[str, Any] = {"relative_volume": relative_volume}
        current = _finite_number(volume.get("current"))
        average = _finite_number(volume.get("avg_20"))
        if current is not None:
            value["current_volume"] = current
        if average is not None:
            value["average_20_volume"] = average
        claims.append(
            _claim(
                ticker=ticker,
                claim_type="relative_volume",
                claim_text=f"Relative volume is {relative_volume:.2f}x ({direction.replace('_', ' ')}).",
                value=value,
                direction=direction,
                observed_at=observed_at,
                timeframe=timeframe,
                evidence_ref=f"technicals.json#/timeframes/{timeframe}/volume",
                provenance=provenance,
                limitations=["Aggregate bar volume; not aggressor-side or footprint data."],
            )
        )
        coverage["relative_volume"] = "available"

    return claims, gaps, coverage


def _pattern_entries(artifact: Mapping[str, Any]) -> list[tuple[str, int, Mapping[str, Any]]]:
    top = artifact.get("patterns")
    if isinstance(top, list) and top:
        return [("top", index, row) for index, row in enumerate(top) if isinstance(row, Mapping)]
    entries: list[tuple[str, int, Mapping[str, Any]]] = []
    frames = artifact.get("timeframes")
    if not isinstance(frames, Mapping):
        return entries
    for timeframe in sorted(str(key) for key in frames):
        frame = frames.get(timeframe)
        patterns = frame.get("patterns") if isinstance(frame, Mapping) else None
        if not isinstance(patterns, list):
            continue
        entries.extend(
            (timeframe, index, row)
            for index, row in enumerate(patterns)
            if isinstance(row, Mapping)
        )
    return entries


def _pattern_claims(
    ticker: str,
    artifact: Mapping[str, Any],
    *,
    supplied_sha256: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], str]:
    artifact_ticker = str(artifact.get("ticker") or ticker).upper()
    if artifact_ticker != ticker:
        return [], [{
            "claim_type": "detected_pattern",
            "reason": f"artifact ticker {artifact_ticker} does not match {ticker}",
            "source": "patterns.json",
        }], "unavailable"
    digest, hash_method = _artifact_digest(artifact, supplied_sha256=supplied_sha256)
    if digest is None:
        return [], [{
            "claim_type": "detected_pattern",
            "reason": "pattern artifact is not hashable",
            "source": "patterns.json",
        }], "unavailable"

    rows = _pattern_entries(artifact)
    if not rows:
        if artifact.get("scan_completed") is True or artifact.get("pattern_count") == 0:
            return [], [], "no_detections"
        return [], [{
            "claim_type": "detected_pattern",
            "reason": "pattern scan evidence is unavailable",
            "source": "patterns.json",
        }], "unavailable"

    claims: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    seen: set[str] = set()
    artifact_as_of = _timestamp(artifact.get("evidence_as_of"))
    for location, index, pattern in rows:
        name = str(pattern.get("pattern_name") or pattern.get("pattern") or pattern.get("name") or "").strip()
        timeframe = str(pattern.get("timeframe") or (location if location != "top" else "unknown"))
        observed_at = _timestamp(pattern.get("end_time")) or artifact_as_of
        if not name or observed_at is None:
            gaps.append({
                "claim_type": "detected_pattern",
                "reason": "pattern name or observation timestamp is unavailable",
                "source": "patterns.json",
            })
            continue
        explicit_direction = str(
            pattern.get("direction") or pattern.get("bias") or pattern.get("expected_direction") or ""
        ).strip().lower()
        direction = explicit_direction if explicit_direction in {
            "bullish", "bearish", "neutral", "bidirectional"
        } else "unavailable"
        limitations = ["Pattern candidate is not a trade signal and requires manual review."]
        if direction == "unavailable":
            limitations.append("The source artifact does not state a directional interpretation.")
        location_ref = (
            f"patterns.json#/patterns/{index}"
            if location == "top"
            else f"patterns.json#/timeframes/{location}/patterns/{index}"
        )
        provenance = _source_provenance(
            ticker=ticker,
            artifact_name="patterns.json",
            artifact=artifact,
            artifact_sha256=digest,
            hash_method=hash_method,
            timeframe=timeframe,
        )
        claim = _claim(
            ticker=ticker,
            claim_type="detected_pattern",
            claim_text=(
                f"Detected pattern candidate '{name}' with direction {direction}."
            ),
            value={
                "pattern_name": name,
                "pattern_id": pattern.get("pattern_id"),
                "status": pattern.get("status") or "candidate",
                "confidence": _finite_number(pattern.get("confidence")),
                "confirmation_level": _finite_number(pattern.get("confirmation_level")),
                "invalidation_level": _finite_number(pattern.get("invalidation_level")),
            },
            direction=direction,
            observed_at=observed_at,
            timeframe=timeframe,
            evidence_ref=location_ref,
            provenance=provenance,
            limitations=limitations,
        )
        dedupe_key = str(pattern.get("pattern_id") or claim["content_sha256"])
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        claims.append(claim)
    status = "available" if claims else "unavailable"
    return claims, gaps, status


def build_current_technical_evidence(
    ticker: str,
    technicals: Mapping[str, Any] | None,
    patterns: Mapping[str, Any] | None,
    *,
    artifact_sha256: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Serialize only traceable current RSI/VWAP/volume/pattern observations.

    Missing values or observation times are represented as explicit gaps.  They
    are never replaced by defaults, derived market data, or generation time.
    """
    symbol = str(ticker or "").upper().strip()
    hashes = artifact_sha256 or {}
    claims: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    coverage = {
        "rsi_14": "unavailable",
        "vwap": "unavailable",
        "relative_volume": "unavailable",
        "detected_patterns": "unavailable",
    }

    if isinstance(technicals, Mapping) and technicals:
        metric_claims, metric_gaps, metric_coverage = _metric_claims(
            symbol,
            technicals,
            supplied_sha256=hashes.get("technicals.json"),
        )
        claims.extend(metric_claims)
        gaps.extend(metric_gaps)
        coverage.update(metric_coverage)
    else:
        gaps.extend(
            {
                "claim_type": claim_type,
                "reason": "technicals.json is unavailable",
                "source": "technicals.json",
            }
            for claim_type in ("rsi_14", "vwap", "relative_volume")
        )

    if isinstance(patterns, Mapping) and patterns:
        pattern_claims, pattern_gaps, pattern_status = _pattern_claims(
            symbol,
            patterns,
            supplied_sha256=hashes.get("patterns.json"),
        )
        claims.extend(pattern_claims)
        gaps.extend(pattern_gaps)
        coverage["detected_patterns"] = pattern_status
    else:
        gaps.append({
            "claim_type": "detected_pattern",
            "reason": "patterns.json is unavailable",
            "source": "patterns.json",
        })

    status = "available" if claims and not gaps else "partial" if claims else "unavailable"
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "ticker": symbol,
        "status": status,
        "coverage": coverage,
        "claims": claims,
        "unavailable_claims": gaps,
        "claim_count": len(claims),
        "research_only": True,
        "limitations": [
            "Claims describe saved observations only; they are not forecasts or trade instructions.",
            "VWAP and volume observations are aggregate-bar proxies, not true order flow.",
        ],
    }
    envelope["envelope_sha256"] = _canonical_sha256(envelope)
    return envelope


__all__ = ["SCHEMA_VERSION", "build_current_technical_evidence"]
